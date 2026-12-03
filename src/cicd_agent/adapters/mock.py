"""
Mock adapter — reads from .scenario_state/*.json files written by inject_scenarios.py.

Used for:
- Offline dry-run demos when real CI/CD systems aren't available.
- Tests that need deterministic failure events without network calls.
- Milestone 2: producing RCA output for every scenario without live systems.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from cicd_agent.adapters.base import BaseAdapter
from cicd_agent.models import (
    ConnectivityResult,
    FailureEvent,
    FailureType,
    SystemName,
)
from cicd_agent.utils.log_sanitiser import sanitise_log

_STATE_DIR = Path(".scenario_state")
_LOG_MAX = 4096


def _load_states(system: str, state_dir: Path | None = None) -> list[dict]:
    """Return all scenario state files whose 'system' field matches."""
    d = state_dir or _STATE_DIR
    if not d.exists():
        return []
    results = []
    for f in sorted(d.glob("*.json")):
        try:
            data = json.loads(f.read_text())
            if data.get("system") == system:
                results.append(data)
        except Exception:
            pass
    return results


class MockWorld:
    """State shared by all mock adapters in one run.

    A real (non-dry-run) rollback flips the service to healthy, so later health
    probes and guard preconditions see the effect, as they would on live systems.
    """

    def __init__(self) -> None:
        self.rolled_back = False


class MockAdapter(BaseAdapter):
    """Generic mock adapter backed by scenario state files."""

    def __init__(
        self,
        system: SystemName,
        state_dir: Path | None = None,
        world: MockWorld | None = None,
    ) -> None:
        self.system = system
        self._system_str = system.value
        self._state_dir = state_dir  # None = use global _STATE_DIR
        self._world = world or MockWorld()

    def _states(self) -> list[dict]:
        return _load_states(self._system_str, self._state_dir)

    def _all_states_in_dir(self) -> list[dict]:
        d = self._state_dir or _STATE_DIR
        if not d.exists():
            return []
        results = []
        for f in sorted(d.glob("*.json")):
            try:
                results.append(json.loads(f.read_text()))
            except Exception:
                pass
        return results

    # ── Connectivity ─────────────────────────────────────────────────────────

    async def check_connectivity(self) -> ConnectivityResult:
        return ConnectivityResult(system=self.system, reachable=True, latency_ms=1.0)

    # ── Detection ─────────────────────────────────────────────────────────────

    async def detect_failures(self) -> list[FailureEvent]:
        events = []
        for state in self._states():
            try:
                ft = FailureType(state["failure_type"])
            except ValueError:
                ft = FailureType.UNKNOWN
            events.append(
                FailureEvent(
                    system=self.system,
                    failure_type=ft,
                    external_id=state["external_id"],
                    title=state["title"],
                    details=state.get("details", {}),
                    commit_sha=state.get("commit_sha"),
                    commit_author=state.get("commit_author"),
                )
            )
        return events

    # ── Investigation data ────────────────────────────────────────────────────

    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        for state in self._states():
            if state["external_id"] == event.external_id:
                data = dict(state)
                if "log_tail" in data:
                    data["log_tail"] = sanitise_log(data["log_tail"], _LOG_MAX)
                # Remove internal keys
                for k in ("system", "failure_type", "injected_at"):
                    data.pop(k, None)
                # Keep is_downstream_of — it's metadata, not a secret
                return data
        return {"note": "No investigation data found in scenario state."}

    # ── Execution ─────────────────────────────────────────────────────────────

    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        if not dry_run and action_id == "argocd_rollback":
            self._world.rolled_back = True
        return {
            "success": True,
            "dry_run": dry_run,
            "message": f"{'[DRY RUN] ' if dry_run else ''}{action_id} on {self._system_str}",
            "params": params,
        }

    # ── Validation ────────────────────────────────────────────────────────────

    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        return {
            "healthy": True,
            "state": "mock_healthy",
            "note": "Mock validation always returns healthy after fix.",
        }

    # ── Helpers used by the policy guard ─────────────────────────────────────

    async def get_changed_files(self, commit_sha: str) -> list[str]:
        for state in self._states():
            if state.get("commit_sha") == commit_sha:
                return state.get("changed_files", [])
        return []

    async def get_deployment_history(self, app_name: str | None = None) -> list[dict]:
        for state in self._states():
            if "deployment_history" in state:
                return state["deployment_history"]
        return []

    async def get_app_health(self) -> str:
        if self._world.rolled_back:
            return "Healthy"
        for state in self._states():
            h = state.get("service_health", {})
            return "Degraded" if not h.get("healthy", True) else "Healthy"
        return "Healthy"

    async def get_job_state(self, job_name: str) -> str:
        for state in self._states():
            d = state.get("details", {})
            if d.get("job_name") == job_name:
                return d.get("result", "UNKNOWN")
        return "UNKNOWN"

    async def get_task_state(self, dag_id: str, run_id: str, task_id: str) -> str:
        for state in self._states():
            d = state.get("details", {})
            if d.get("dag_id") == dag_id and d.get("task_id") == task_id:
                return d.get("state", "unknown")
        return "unknown"

    async def check_health(self) -> dict[str, Any]:
        """Return service health from scenario state.

        For traffic_api, also looks in argocd state files since the bad
        deployment state includes service_health under system='argocd'.
        """
        if self._world.rolled_back:
            return {"healthy": True, "error_rate_pct": 0.4, "p95_latency_ms": 110.0}
        for state in self._states():
            if "service_health" in state:
                return state["service_health"]
        # For traffic_api — look in all state files for service_health
        if self._system_str == "traffic_api":
            for state in self._all_states_in_dir():
                if "service_health" in state and state.get("system") in ("argocd", "traffic_api"):
                    return state["service_health"]
        return {"healthy": True, "error_rate_pct": 0.0, "p95_latency_ms": 0.0}

    async def create_issue(
        self,
        title: str,
        body: str,
        assignee: str | None = None,
        labels: list[str] | None = None,
    ) -> dict[str, Any]:
        return {
            "html_url": f"https://github.com/example/traffic-api/issues/mock-{int(time.time())}",
            "number": 999,
            "title": title,
        }


def build_mock_adapters(state_dir: Path | None = None) -> dict[str, "MockAdapter"]:
    """Return a full set of mock adapters covering all five systems, sharing one MockWorld."""
    world = MockWorld()
    return {
        "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir, world),
        "jenkins": MockAdapter(SystemName.JENKINS, state_dir, world),
        "argocd": MockAdapter(SystemName.ARGOCD, state_dir, world),
        "airflow": MockAdapter(SystemName.AIRFLOW, state_dir, world),
        "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir, world),
    }
