"""
Policy guard — the deterministic layer between the AI proposal and execution.

The AI model proposes an action ID. The guard:
1. Verifies the action is in the runbook (allow-list).
2. Checks the action applies to the incident's failure type.
3. Checks the attempt count is within the allowed limit.
4. Evaluates every live precondition against the real system.
5. Returns a PolicyDecision with a full audit trail of every precondition result.

Nothing executes if the guard denies.

Precondition types
------------------
run_attempt_limit  : checks the actual run_attempt field from the event details.
files_changed      : fetches changed files from GitHub; all must match allowed_patterns.
service_health     : pings the system; optionally requires healthy or unhealthy state.
deployment_history : checks there are enough revisions to roll back to.
pipeline_state     : checks the job/app/task is in one of the expected states.
no_active_incident : checks memory to ensure this incident hasn't already been handled.
time_window        : checks the current UTC hour is within an allowed maintenance window.

Fail-closed contract
--------------------
Any exception during a precondition check counts as a failure and denies the action.
If a system cannot be reached, the precondition cannot be verified and the action is denied.
"""

from __future__ import annotations

import fnmatch
from datetime import datetime, timezone
from pathlib import PurePosixPath
from typing import Any

from cicd_agent.guardrails.runbook import RunbookLoader
from cicd_agent.models import (
    Investigation,
    PolicyDecision,
    RunbookAction,
)


class PolicyGuard:
    def __init__(
        self,
        runbook: RunbookLoader,
        adapters: dict[str, Any],
        memory: Any = None,
    ) -> None:
        """
        Parameters
        ----------
        runbook:  Loaded runbook configuration.
        adapters: Dict mapping system name strings to their adapter instances.
        memory:   Optional FailureMemory instance used for no_active_incident checks.
        """
        self._runbook = runbook
        self._adapters = adapters
        self._memory = memory

    async def evaluate(
        self,
        investigation: Investigation,
        proposed_action_id: str,
        incident_attempts: int = 0,
        attempts: int | None = None,
    ) -> PolicyDecision:
        """Return a PolicyDecision for the proposed action.

        All four checks must pass in order:
        1. Allow-list membership
        2. Failure type applicability
        3. Attempt limit
        4. All live preconditions (fail-closed)
        """
        # Support both keyword names for backward compat
        if attempts is not None:
            incident_attempts = attempts

        # ── 1. Allow-list ─────────────────────────────────────────────────────
        action = self._runbook.get(proposed_action_id)
        if action is None:
            return PolicyDecision(
                allowed=False,
                denial_reason=(
                    f"Action '{proposed_action_id}' is not in the runbook allow-list. "
                    f"Allowed actions: {self._runbook.all_action_ids}"
                ),
            )

        # ── 2. Failure type applicability ─────────────────────────────────────
        failure_type = investigation.failure_event.failure_type.value
        if failure_type not in action.applies_to:
            return PolicyDecision(
                allowed=False,
                action=action,
                denial_reason=(
                    f"Action '{proposed_action_id}' does not apply to failure type "
                    f"'{failure_type}'. Allowed types: {action.applies_to}"
                ),
            )

        # ── 3. Attempt limit ──────────────────────────────────────────────────
        if incident_attempts >= action.max_attempts:
            return PolicyDecision(
                allowed=False,
                action=action,
                denial_reason=(
                    f"Attempt limit reached: {incident_attempts}/{action.max_attempts} "
                    f"for action '{proposed_action_id}'. Escalating."
                ),
            )

        # ── 4. Live preconditions ─────────────────────────────────────────────
        precondition_results: list[dict[str, Any]] = []
        for precondition in action.preconditions:
            result = await self._check_precondition(precondition, investigation, action)
            precondition_results.append(result)
            if not result["passed"]:
                return PolicyDecision(
                    allowed=False,
                    action=action,
                    denial_reason=(
                        f"Precondition failed: {result['description']} "
                        f"\u2014 {result['reason']}"
                    ),
                    precondition_results=precondition_results,
                )

        return PolicyDecision(
            allowed=True,
            action=action,
            precondition_results=precondition_results,
        )

    # ── Precondition dispatcher ───────────────────────────────────────────────

    async def _check_precondition(
        self,
        precondition: Any,
        investigation: Investigation,
        action: RunbookAction,
    ) -> dict[str, Any]:
        ptype = precondition.type
        description = precondition.description

        try:
            if ptype == "run_attempt_limit":
                return await self._check_run_attempt_limit(precondition, investigation)
            elif ptype == "files_changed":
                return await self._check_files_changed(precondition, investigation)
            elif ptype == "service_health":
                return await self._check_service_health(precondition)
            elif ptype == "deployment_history":
                return await self._check_deployment_history(precondition)
            elif ptype == "pipeline_state":
                return await self._check_pipeline_state(precondition, investigation)
            elif ptype == "no_active_incident":
                return await self._check_no_active_incident(precondition, investigation)
            elif ptype == "time_window":
                return await self._check_time_window(precondition)
            else:
                # Unknown precondition type — fail closed
                return {
                    "type": ptype,
                    "passed": False,
                    "description": description,
                    "reason": (
                        f"Unknown precondition type '{ptype}'. "
                        "Add a handler in policy_guard.py or remove from runbook."
                    ),
                }
        except Exception as exc:
            # Fail closed: any exception during a precondition check denies the action.
            return {
                "type": ptype,
                "passed": False,
                "description": description,
                "reason": f"Precondition check raised an exception (fail-closed): {exc}",
                "exception": str(exc),
            }

    # ── run_attempt_limit ─────────────────────────────────────────────────────

    async def _check_run_attempt_limit(
        self, precondition: Any, investigation: Investigation
    ) -> dict[str, Any]:
        """Reject if the run has already been attempted more than `max` times."""
        max_attempts = precondition.max
        event = investigation.failure_event
        current_attempt = event.details.get("run_attempt", 1)

        passed = int(current_attempt) <= int(max_attempts)
        return {
            "type": "run_attempt_limit",
            "passed": passed,
            "description": precondition.description,
            "current_attempt": current_attempt,
            "max_attempts": max_attempts,
            "reason": (
                f"Run attempt {current_attempt} is within the limit of {max_attempts}"
                if passed
                else (
                    f"Run attempt {current_attempt} exceeds limit {max_attempts} "
                    "— this is not a transient failure"
                )
            ),
        }

    # ── files_changed ─────────────────────────────────────────────────────────

    async def _check_files_changed(
        self, precondition: Any, investigation: Investigation
    ) -> dict[str, Any]:
        """Deny re-runs when the commit modifies files outside the allowed patterns."""
        event = investigation.failure_event
        commit_sha = event.commit_sha

        if not commit_sha:
            return {
                "type": "files_changed",
                "passed": False,
                "description": precondition.description,
                "reason": "No commit SHA available — cannot check changed files (fail-closed)",
            }

        github_adapter = self._adapters.get("github_actions")
        if github_adapter is None:
            return {
                "type": "files_changed",
                "passed": False,
                "description": precondition.description,
                "reason": "GitHub adapter not registered — fail closed",
            }

        try:
            changed_files = await github_adapter.get_changed_files(commit_sha)
        except Exception as exc:
            return {
                "type": "files_changed",
                "passed": False,
                "description": precondition.description,
                "reason": f"Could not fetch changed files: {exc} — fail closed",
            }

        allowed_patterns: list[str] = getattr(precondition, "allowed_patterns", [])

        def _matches_any(filepath: str, patterns: list[str]) -> bool:
            p = PurePosixPath(filepath)
            for pattern in patterns:
                if p.match(pattern):
                    return True
                # Strip leading "**/" so "**/*.md" also matches root-level "README.md"
                stripped = pattern
                while stripped.startswith("**/"):
                    stripped = stripped[3:]
                if fnmatch.fnmatch(p.name, stripped):
                    return True
            return False

        disallowed = [f for f in changed_files if not _matches_any(f, allowed_patterns)]
        passed = len(disallowed) == 0

        return {
            "type": "files_changed",
            "passed": passed,
            "description": precondition.description,
            "changed_files": changed_files,
            "disallowed_files": disallowed,
            "allowed_patterns": allowed_patterns,
            "reason": (
                f"All {len(changed_files)} changed file(s) match the allowed patterns"
                if passed
                else (
                    f"Commit changes code or configuration files outside the allowed patterns: "
                    f"{disallowed}. This is not a transient failure — a re-run would hide a defect."
                )
            ),
        }

    # ── service_health ────────────────────────────────────────────────────────

    async def _check_service_health(self, precondition: Any) -> dict[str, Any]:
        """Verify a system is reachable, and optionally that it is healthy/unhealthy."""
        target = precondition.target
        require_unhealthy = getattr(precondition, "require_unhealthy", False)
        require_healthy = getattr(precondition, "require_healthy", False)

        adapter = self._adapters.get(target)
        if adapter is None:
            return {
                "type": "service_health",
                "passed": False,
                "description": precondition.description,
                "target": target,
                "reason": f"No adapter registered for system '{target}' — fail closed",
            }

        # Always check basic connectivity first
        try:
            connectivity = await adapter.check_connectivity()
        except Exception as exc:
            return {
                "type": "service_health",
                "passed": False,
                "description": precondition.description,
                "target": target,
                "reason": f"Connectivity check for '{target}' raised an exception: {exc} — fail closed",
            }

        if not connectivity.reachable:
            return {
                "type": "service_health",
                "passed": False,
                "description": precondition.description,
                "target": target,
                "reason": f"System '{target}' is unreachable: {connectivity.error}",
            }

        # For traffic_api (and any adapter with check_health), do a deep health check
        has_health_check = hasattr(adapter, "check_health") and callable(adapter.check_health)
        if has_health_check and (require_unhealthy or require_healthy or target == "traffic_api"):
            try:
                health = await adapter.check_health()
            except Exception as exc:
                return {
                    "type": "service_health",
                    "passed": False,
                    "description": precondition.description,
                    "target": target,
                    "reason": f"Health check for '{target}' raised an exception: {exc} — fail closed",
                }

            is_healthy = health.get("healthy", False)

            if require_unhealthy and is_healthy:
                return {
                    "type": "service_health",
                    "passed": False,
                    "description": precondition.description,
                    "target": target,
                    "health": health,
                    "reason": (
                        f"Service '{target}' is currently healthy "
                        "(error_rate={error_rate:.1f}%, p95={p95:.0f}ms) — "
                        "rollback is not needed".format(
                            error_rate=health.get("error_rate_pct", 0),
                            p95=health.get("p95_latency_ms", 0),
                        )
                    ),
                }
            if require_healthy and not is_healthy:
                return {
                    "type": "service_health",
                    "passed": False,
                    "description": precondition.description,
                    "target": target,
                    "health": health,
                    "reason": (
                        f"Upstream service '{target}' is still unhealthy "
                        f"(error_rate={health.get('error_rate_pct', '?')}%) — "
                        "do not act on downstream failures while root cause is live"
                    ),
                }

        return {
            "type": "service_health",
            "passed": True,
            "description": precondition.description,
            "target": target,
            "reason": f"System '{target}' is reachable",
            "latency_ms": connectivity.latency_ms,
        }

    # ── deployment_history ────────────────────────────────────────────────────

    async def _check_deployment_history(self, precondition: Any) -> dict[str, Any]:
        """Verify there is at least one previous revision to roll back to."""
        min_revisions = getattr(precondition, "min_revisions", 2)
        argocd = self._adapters.get("argocd")

        if argocd is None:
            return {
                "type": "deployment_history",
                "passed": False,
                "description": precondition.description,
                "reason": "Argo CD adapter not registered — fail closed",
            }

        try:
            history = await argocd.get_deployment_history()
        except Exception as exc:
            return {
                "type": "deployment_history",
                "passed": False,
                "description": precondition.description,
                "reason": f"Could not fetch deployment history: {exc} — fail closed",
            }

        passed = len(history) >= min_revisions
        return {
            "type": "deployment_history",
            "passed": passed,
            "description": precondition.description,
            "revision_count": len(history),
            "min_revisions": min_revisions,
            "reason": (
                f"{len(history)} revision(s) in history — rollback target exists"
                if passed
                else (
                    f"Only {len(history)} revision(s) in history "
                    f"(minimum {min_revisions} required) — cannot roll back"
                )
            ),
        }

    # ── pipeline_state ────────────────────────────────────────────────────────

    async def _check_pipeline_state(
        self, precondition: Any, investigation: Investigation
    ) -> dict[str, Any]:
        """Verify the job/app/task is currently in one of the expected states."""
        target = precondition.target
        allowed_states: list[str] = getattr(precondition, "allowed_states", [])
        event = investigation.failure_event

        adapter = self._adapters.get(target)
        if adapter is None:
            return {
                "type": "pipeline_state",
                "passed": False,
                "description": precondition.description,
                "target": target,
                "reason": f"No adapter for '{target}' — fail closed",
            }

        try:
            if target == "jenkins":
                job_name = event.details.get("job_name")
                if not job_name:
                    return {
                        "type": "pipeline_state",
                        "passed": False,
                        "description": precondition.description,
                        "reason": "No job_name in event details — cannot check pipeline state",
                    }
                current_state = await adapter.get_job_state(job_name)

            elif target == "argocd":
                current_state = await adapter.get_app_health()

            elif target == "airflow":
                dag_id = event.details.get("dag_id")
                run_id = event.details.get("run_id")
                task_id = event.details.get("task_id")
                if not all([dag_id, run_id, task_id]):
                    return {
                        "type": "pipeline_state",
                        "passed": False,
                        "description": precondition.description,
                        "reason": "Missing dag_id/run_id/task_id in event details",
                    }
                current_state = await adapter.get_task_state(dag_id, run_id, task_id)

            elif target == "github_actions":
                # For GitHub, we check using the run status from event details
                current_state = event.details.get("conclusion", event.details.get("status", "unknown"))

            else:
                return {
                    "type": "pipeline_state",
                    "passed": False,
                    "description": precondition.description,
                    "reason": (
                        f"pipeline_state check is not implemented for target '{target}'. "
                        "Add a handler in policy_guard.py."
                    ),
                }
        except Exception as exc:
            return {
                "type": "pipeline_state",
                "passed": False,
                "description": precondition.description,
                "reason": f"State check for '{target}' raised an exception: {exc} — fail closed",
            }

        passed = current_state in allowed_states
        return {
            "type": "pipeline_state",
            "passed": passed,
            "description": precondition.description,
            "target": target,
            "current_state": current_state,
            "allowed_states": allowed_states,
            "reason": (
                f"State '{current_state}' is in the allowed set {allowed_states}"
                if passed
                else (
                    f"State '{current_state}' is not in the allowed set {allowed_states} "
                    f"for target '{target}'"
                )
            ),
        }

    # ── no_active_incident ────────────────────────────────────────────────────

    async def _check_no_active_incident(
        self, precondition: Any, investigation: Investigation
    ) -> dict[str, Any]:
        """Deny the action if the incident has already been handled in memory."""
        if self._memory is None:
            # No memory configured — this check cannot be performed
            return {
                "type": "no_active_incident",
                "passed": True,
                "description": precondition.description,
                "reason": "Memory not configured — skipping deduplication check",
            }

        incident_id = getattr(investigation, "_incident_id", None)
        if incident_id is None:
            return {
                "type": "no_active_incident",
                "passed": True,
                "description": precondition.description,
                "reason": "No incident ID available — skipping deduplication check",
            }

        already_handled = self._memory.has_handled(incident_id)
        return {
            "type": "no_active_incident",
            "passed": not already_handled,
            "description": precondition.description,
            "incident_id": incident_id,
            "reason": (
                "Incident has not been handled before — safe to act"
                if not already_handled
                else f"Incident '{incident_id}' was already handled in a previous run — skipping"
            ),
        }

    # ── time_window ───────────────────────────────────────────────────────────

    async def _check_time_window(self, precondition: Any) -> dict[str, Any]:
        """Allow the action only during a configured UTC time window (optional guard)."""
        allowed_hours: list[int] = getattr(precondition, "allowed_hours_utc", list(range(24)))
        now_utc = datetime.now(timezone.utc)
        current_hour = now_utc.hour

        passed = current_hour in allowed_hours
        return {
            "type": "time_window",
            "passed": passed,
            "description": precondition.description,
            "current_hour_utc": current_hour,
            "allowed_hours_utc": allowed_hours,
            "reason": (
                f"Current UTC hour {current_hour} is within allowed window {allowed_hours}"
                if passed
                else (
                    f"Current UTC hour {current_hour} is outside the allowed window {allowed_hours} "
                    "— action deferred to next allowed window"
                )
            ),
        }
