"""
Tests for the policy guard — Deliverable D4.

These run entirely offline: no real CI/CD systems, no AI model calls.
They prove:
- Allow-list enforcement (unknown action IDs are denied)
- Failure type applicability
- Attempt limit enforcement
- Precondition failures cause denial (fail-closed)
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from cicd_agent.guardrails.policy_guard import PolicyGuard
from cicd_agent.guardrails.runbook import RunbookLoader
from cicd_agent.models import (
    FailureEvent,
    FailureType,
    Investigation,
    SystemName,
)


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def runbook(tmp_path):
    """Write a minimal runbook and return a RunbookLoader."""
    content = """
version: "1.0"
actions:
  - id: github_rerun_failed_jobs
    description: Re-run failed GitHub Actions jobs.
    applies_to:
      - github_actions_failure
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: run_attempt_limit
        max: 2
        description: "Do not retry more than twice."
      - type: files_changed
        allowed_patterns:
          - "**/*.md"
          - "docs/**"
        description: "Only retry for doc-only commits."
      - type: service_health
        target: github_actions
        description: "GitHub must be reachable."

  - id: argocd_rollback
    description: Roll back Argo CD app.
    applies_to:
      - bad_deployment
    risk_level: medium
    approval_mode: human
    max_attempts: 1
    preconditions:
      - type: service_health
        target: argocd
        description: "Argo CD must be reachable."
      - type: deployment_history
        min_revisions: 2
        description: "Must have a previous revision."

  - id: escalate_to_commit_author
    description: Escalate to commit author.
    applies_to:
      - code_defect
      - github_actions_failure
      - bad_deployment
    risk_level: low
    approval_mode: auto
    max_attempts: 1
    preconditions: []
"""
    p = tmp_path / "runbook.yaml"
    p.write_text(content)
    return RunbookLoader(p)


def _make_github_event(
    run_attempt: int = 1,
    commit_sha: str = "abc123",
) -> FailureEvent:
    return FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.GITHUB_ACTIONS_FAILURE,
        external_id="run-99",
        title="CI failed",
        details={
            "run_id": 99,
            "run_attempt": run_attempt,
            "workflow_name": "ci",
            "branch": "main",
        },
        commit_sha=commit_sha,
    )


def _make_investigation(event: FailureEvent, action_id: str) -> Investigation:
    return Investigation(
        failure_event=event,
        root_cause_summary="Flaky test",
        is_transient=True,
        is_code_defect=False,
        proposed_action_id=action_id,
        reasoning="Timing issue in test.",
    )


# ── Allow-list tests ──────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_unknown_action_denied(runbook):
    """An action not in the runbook must be denied."""
    adapters: dict = {}
    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event()
    investigation = _make_investigation(event, "some_unknown_action")

    decision = await guard.evaluate(investigation, "some_unknown_action", attempts=0)

    assert not decision.allowed
    assert "not in the runbook" in decision.denial_reason.lower()


# ── Failure type applicability ────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_wrong_failure_type_denied(runbook):
    """argocd_rollback must not apply to a github_actions_failure."""
    adapters: dict = {}
    guard = PolicyGuard(runbook, adapters)

    event = _make_github_event()
    investigation = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(investigation, "argocd_rollback", attempts=0)

    assert not decision.allowed
    assert "does not apply" in decision.denial_reason.lower()


# ── Attempt limit ─────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_attempt_limit_enforced(runbook):
    """When attempts >= max_attempts, the action must be denied."""
    adapters: dict = {}
    guard = PolicyGuard(runbook, adapters)

    event = _make_github_event()
    investigation = _make_investigation(event, "github_rerun_failed_jobs")

    # max_attempts is 2; passing attempts=2 should be denied
    decision = await guard.evaluate(investigation, "github_rerun_failed_jobs", attempts=2)

    assert not decision.allowed
    assert "attempt limit" in decision.denial_reason.lower()


# ── Precondition: run attempt limit ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_attempt_limit_precondition_passes(runbook):
    """run_attempt=1 is within the limit of 2 — precondition should pass."""
    # Mock adapters: GitHub reachable, all changed files are docs
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(
        return_value=MagicMock(reachable=True, latency_ms=50, error=None)
    )
    github_mock.get_changed_files = AsyncMock(return_value=["README.md", "docs/guide.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    investigation = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(investigation, "github_rerun_failed_jobs", attempts=0)

    assert decision.allowed, f"Expected allowed but got: {decision.denial_reason}"


# ── Precondition: files changed ───────────────────────────────────────────────


@pytest.mark.asyncio
async def test_code_file_change_blocks_rerun(runbook):
    """A commit that changes a .py file must NOT be retried — it's a code defect."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(
        return_value=MagicMock(reachable=True, latency_ms=50, error=None)
    )
    github_mock.get_changed_files = AsyncMock(return_value=["src/service.py", "README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    investigation = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(investigation, "github_rerun_failed_jobs", attempts=0)

    assert not decision.allowed
    assert "code" in decision.denial_reason.lower()


# ── Precondition: service health (fail closed) ────────────────────────────────


@pytest.mark.asyncio
async def test_unreachable_system_denies_action(runbook):
    """If GitHub is unreachable, the action must be denied (fail-closed)."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(
        return_value=MagicMock(reachable=False, latency_ms=None, error="Connection refused")
    )
    github_mock.get_changed_files = AsyncMock(return_value=["README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    investigation = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(investigation, "github_rerun_failed_jobs", attempts=0)

    assert not decision.allowed
    assert "unreachable" in decision.denial_reason.lower()


# ── Escalation action is always allowed ───────────────────────────────────────


@pytest.mark.asyncio
async def test_escalation_always_allowed(runbook):
    """escalate_to_commit_author has no preconditions and should always be allowed."""
    guard = PolicyGuard(runbook, adapters={})
    event = _make_github_event()
    investigation = Investigation(
        failure_event=event,
        root_cause_summary="Code defect",
        is_transient=False,
        is_code_defect=True,
        proposed_action_id="escalate_to_commit_author",
        reasoning="Commit changed business logic.",
    )
    # Override failure type for this event to code_defect
    event2 = FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.CODE_DEFECT,
        external_id="run-100",
        title="Code defect",
        details={"run_attempt": 1},
    )
    investigation2 = Investigation(
        failure_event=event2,
        root_cause_summary="Code defect",
        is_transient=False,
        is_code_defect=True,
        proposed_action_id="escalate_to_commit_author",
        reasoning="Commit changed business logic.",
    )

    decision = await guard.evaluate(investigation2, "escalate_to_commit_author", attempts=0)
    assert decision.allowed


# ── Deployment history precondition ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_rollback_denied_without_history(runbook):
    """argocd_rollback must be denied if there is only one revision in history."""
    argocd_mock = AsyncMock()
    argocd_mock.check_connectivity = AsyncMock(
        return_value=MagicMock(reachable=True, latency_ms=20, error=None)
    )
    argocd_mock.get_deployment_history = AsyncMock(return_value=[{"id": 1}])  # only 1 revision
    adapters = {"argocd": argocd_mock}

    guard = PolicyGuard(runbook, adapters)
    event = FailureEvent(
        system=SystemName.ARGOCD,
        failure_type=FailureType.BAD_DEPLOYMENT,
        external_id="traffic-api",
        title="App degraded",
        details={"app_name": "traffic-api"},
    )
    investigation = Investigation(
        failure_event=event,
        root_cause_summary="Bad deployment",
        is_transient=False,
        is_code_defect=False,
        proposed_action_id="argocd_rollback",
        reasoning="Service returned 500s after deploy.",
    )

    decision = await guard.evaluate(investigation, "argocd_rollback", attempts=0)

    assert not decision.allowed
    assert "cannot roll back" in decision.denial_reason.lower()
