"""
Guard denial tests — Deliverable D4 (core Milestone 3 requirement).

Proves that the policy guard denies every unsafe or out-of-policy action.

Coverage:
- Unknown action not in runbook
- Action applied to wrong failure type
- Attempt limit exceeded
- Code file changed (re-run would hide defect)
- Run attempt already at limit
- System unreachable (fail-closed)
- No deployment history (rollback impossible)
- Service healthy when rollback requires unhealthy
- Service unhealthy when downstream fix requires healthy upstream
- Task not in failed state (pipeline_state check)
- medium-risk action without human approval_mode in runbook → validator catches it
- time_window outside allowed hours
- Empty changed files list (no commit SHA)
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from cicd_agent.guardrails.policy_guard import PolicyGuard
from cicd_agent.guardrails.runbook import RunbookLoader
from cicd_agent.models import (
    FailureEvent,
    FailureType,
    Investigation,
    SystemName,
)

# ── Shared runbook fixture ────────────────────────────────────────────────────

RUNBOOK_YAML = """
version: "1.0"
actions:
  - id: github_rerun_failed_jobs
    description: Re-run failed GitHub Actions jobs.
    applies_to: [github_actions_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: run_attempt_limit
        max: 2
        description: "Max 2 retries."
      - type: files_changed
        allowed_patterns: ["**/*.md", "docs/**"]
        description: "Doc-only commits only."
      - type: service_health
        target: github_actions
        description: "GitHub must be reachable."

  - id: argocd_rollback
    description: Roll back Argo CD app.
    applies_to: [bad_deployment]
    risk_level: medium
    approval_mode: human
    max_attempts: 1
    preconditions:
      - type: service_health
        target: traffic_api
        require_unhealthy: true
        description: "Service must be unhealthy."
      - type: deployment_history
        min_revisions: 2
        description: "Must have a previous revision."
      - type: service_health
        target: argocd
        description: "Argo CD must be reachable."

  - id: airflow_clear_task
    description: Clear a failed Airflow task.
    applies_to: [airflow_task_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: service_health
        target: traffic_api
        require_healthy: true
        description: "Upstream must be healthy before clearing downstream task."
      - type: service_health
        target: airflow
        description: "Airflow must be reachable."
      - type: pipeline_state
        target: airflow
        allowed_states: [failed, upstream_failed]
        description: "Task must be in failed state."

  - id: jenkins_rebuild
    description: Trigger a new Jenkins build.
    applies_to: [jenkins_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: service_health
        target: jenkins
        description: "Jenkins must be reachable."
      - type: pipeline_state
        target: jenkins
        allowed_states: [FAILURE, UNSTABLE]
        description: "Job must be in failure state."

  - id: escalate_to_commit_author
    description: Escalate to commit author.
    applies_to: [code_defect, github_actions_failure, bad_deployment, jenkins_failure, airflow_task_failure, unknown]
    risk_level: low
    approval_mode: auto
    max_attempts: 1
    preconditions: []

  - id: action_with_time_window
    description: Only runs during business hours UTC.
    applies_to: [github_actions_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 1
    preconditions:
      - type: time_window
        allowed_hours_utc: [8, 9, 10, 11, 12, 13, 14, 15, 16, 17]
        description: "Only run during business hours (08:00-17:59 UTC)."
"""


@pytest.fixture
def runbook(tmp_path: Path) -> RunbookLoader:
    p = tmp_path / "runbook.yaml"
    p.write_text(RUNBOOK_YAML)
    return RunbookLoader(p)


def _make_github_event(
    run_attempt: int = 1,
    commit_sha: str = "abc123",
    failure_type: FailureType = FailureType.GITHUB_ACTIONS_FAILURE,
) -> FailureEvent:
    return FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=failure_type,
        external_id="run-99",
        title="CI failed",
        details={"run_id": 99, "run_attempt": run_attempt, "workflow_name": "CI", "branch": "main"},
        commit_sha=commit_sha,
        commit_author="dev",
    )


def _make_argocd_event() -> FailureEvent:
    return FailureEvent(
        system=SystemName.ARGOCD,
        failure_type=FailureType.BAD_DEPLOYMENT,
        external_id="traffic-api",
        title="App degraded",
        details={"app_name": "traffic-api"},
    )


def _make_airflow_event(task_state: str = "failed") -> FailureEvent:
    return FailureEvent(
        system=SystemName.AIRFLOW,
        failure_type=FailureType.AIRFLOW_TASK_FAILURE,
        external_id="dag/run/task",
        title="Task failed",
        details={"dag_id": "my_dag", "run_id": "run_1", "task_id": "task_1"},
    )


def _make_investigation(event: FailureEvent, action_id: str) -> Investigation:
    return Investigation(
        failure_event=event,
        root_cause_summary="Test",
        is_transient=True,
        is_code_defect=False,
        proposed_action_id=action_id,
        reasoning="Test reasoning",
    )


def _reachable_mock(latency: float = 10.0):
    return MagicMock(reachable=True, latency_ms=latency, error=None)


def _unreachable_mock(error: str = "Connection refused"):
    return MagicMock(reachable=False, latency_ms=None, error=error)


# ═══════════════════════════════════════════════════════════════════════════════
# 1. ALLOW-LIST CHECKS
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_unknown_action_denied(runbook):
    """An action not in the runbook must be denied with an informative message."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "action_that_does_not_exist")

    decision = await guard.evaluate(inv, "action_that_does_not_exist")

    assert not decision.allowed
    assert "not in the runbook" in decision.denial_reason.lower()
    assert "action_that_does_not_exist" in decision.denial_reason


@pytest.mark.asyncio
async def test_empty_string_action_denied(runbook):
    """An empty action ID is not in the runbook."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "")

    decision = await guard.evaluate(inv, "")

    assert not decision.allowed


# ═══════════════════════════════════════════════════════════════════════════════
# 2. FAILURE TYPE APPLICABILITY
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_argocd_rollback_denied_for_github_failure(runbook):
    """argocd_rollback must NOT apply to github_actions_failure."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "does not apply" in decision.denial_reason.lower()
    assert "github_actions_failure" in decision.denial_reason


@pytest.mark.asyncio
async def test_github_rerun_denied_for_bad_deployment(runbook):
    """github_rerun_failed_jobs must NOT apply to bad_deployment."""
    guard = PolicyGuard(runbook, {})
    event = _make_argocd_event()
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed


@pytest.mark.asyncio
async def test_airflow_clear_denied_for_jenkins_failure(runbook):
    """airflow_clear_task must NOT apply to jenkins_failure."""
    guard = PolicyGuard(runbook, {})
    event = FailureEvent(
        system=SystemName.JENKINS,
        failure_type=FailureType.JENKINS_FAILURE,
        external_id="job#1",
        title="Jenkins failed",
        details={"job_name": "build", "run_attempt": 1},
    )
    inv = _make_investigation(event, "airflow_clear_task")

    decision = await guard.evaluate(inv, "airflow_clear_task")

    assert not decision.allowed


# ═══════════════════════════════════════════════════════════════════════════════
# 3. ATTEMPT LIMIT
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_attempt_limit_exactly_at_max_denied(runbook):
    """attempts == max_attempts must be denied."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs", attempts=2)

    assert not decision.allowed
    assert "attempt limit" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_attempt_limit_exceeded_denied(runbook):
    """attempts > max_attempts must be denied."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs", attempts=99)

    assert not decision.allowed


@pytest.mark.asyncio
async def test_attempt_limit_one_below_max_allowed(runbook):
    """attempts = max_attempts - 1 must be allowed (preconditions satisfied separately)."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    # max_attempts=2, so attempts=1 should be allowed
    decision = await guard.evaluate(inv, "github_rerun_failed_jobs", attempts=1)

    assert decision.allowed, f"Expected allowed but got: {decision.denial_reason}"


# ═══════════════════════════════════════════════════════════════════════════════
# 4. RUN ATTEMPT LIMIT PRECONDITION (live check from event details)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_run_attempt_exceeds_precondition_limit_denied(runbook):
    """run_attempt=3 with max=2 in precondition → denied even if incident_attempts=0."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    # run_attempt=3 in event details exceeds the precondition limit of 2
    event = _make_github_event(run_attempt=3)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs", attempts=0)

    assert not decision.allowed
    assert "exceeds limit" in decision.denial_reason.lower()


# ═══════════════════════════════════════════════════════════════════════════════
# 5. FILES CHANGED PRECONDITION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_code_file_blocks_rerun(runbook):
    """A commit that changes a .py file must NOT be retried."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["src/service.py", "README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed
    assert "code" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_config_file_blocks_rerun(runbook):
    """A commit that changes a .yaml config file must NOT be retried."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    # kubernetes manifests are code/config, not documentation
    github_mock.get_changed_files = AsyncMock(return_value=["k8s/deployment.yaml"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed


@pytest.mark.asyncio
async def test_no_commit_sha_blocks_rerun(runbook):
    """Missing commit SHA → cannot verify changed files → fail closed."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.GITHUB_ACTIONS_FAILURE,
        external_id="run-no-sha",
        title="CI failed",
        details={"run_id": 1, "run_attempt": 1, "workflow_name": "CI", "branch": "main"},
        commit_sha=None,  # no SHA
    )
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed
    assert "commit sha" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_github_adapter_missing_blocks_rerun(runbook):
    """No GitHub adapter registered → cannot verify changed files → fail closed."""
    guard = PolicyGuard(runbook, {})  # empty adapters
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed


@pytest.mark.asyncio
async def test_doc_only_commit_allows_rerun(runbook):
    """A doc-only commit (README.md) with attempt=1 → rerun allowed."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["README.md", "docs/guide.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert decision.allowed, f"Expected allowed: {decision.denial_reason}"


# ═══════════════════════════════════════════════════════════════════════════════
# 6. SERVICE HEALTH PRECONDITION (fail-closed)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_github_unreachable_denies_rerun(runbook):
    """GitHub unreachable → all preconditions that need GitHub fail → denied."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_unreachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed
    assert "unreachable" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_argocd_unreachable_denies_rollback(runbook):
    """Argo CD unreachable → rollback denied."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(return_value={"healthy": False, "error_rate_pct": 50})

    argocd_mock = AsyncMock()
    argocd_mock.check_connectivity = AsyncMock(return_value=_unreachable_mock("ECONNREFUSED"))
    argocd_mock.get_deployment_history = AsyncMock(return_value=[{"id": 1}, {"id": 2}])

    adapters = {"traffic_api": traffic_mock, "argocd": argocd_mock}
    guard = PolicyGuard(runbook, adapters)
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "unreachable" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_no_adapter_for_system_denies(runbook):
    """No adapter registered for a required system → fail closed."""
    guard = PolicyGuard(runbook, {})  # no adapters at all
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "fail closed" in decision.denial_reason.lower()


# ═══════════════════════════════════════════════════════════════════════════════
# 7. REQUIRE_UNHEALTHY / REQUIRE_HEALTHY SERVICE HEALTH
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_rollback_denied_when_service_is_healthy(runbook):
    """argocd_rollback must be denied if the traffic-api is currently healthy."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(
        return_value={"healthy": True, "error_rate_pct": 0.1, "p95_latency_ms": 50}
    )
    adapters = {"traffic_api": traffic_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "healthy" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_airflow_clear_denied_when_upstream_unhealthy(runbook):
    """airflow_clear_task must be denied if the upstream traffic-api is still unhealthy."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(
        return_value={"healthy": False, "error_rate_pct": 42}
    )
    adapters = {"traffic_api": traffic_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_airflow_event()
    inv = _make_investigation(event, "airflow_clear_task")

    decision = await guard.evaluate(inv, "airflow_clear_task")

    assert not decision.allowed
    assert "unhealthy" in decision.denial_reason.lower()


# ═══════════════════════════════════════════════════════════════════════════════
# 8. DEPLOYMENT HISTORY PRECONDITION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_rollback_denied_with_no_history(runbook):
    """argocd_rollback must be denied if there is no deployment history."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(return_value={"healthy": False, "error_rate_pct": 50})

    argocd_mock = AsyncMock()
    argocd_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    argocd_mock.get_deployment_history = AsyncMock(return_value=[])  # no history

    adapters = {"traffic_api": traffic_mock, "argocd": argocd_mock}
    guard = PolicyGuard(runbook, adapters)
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "cannot roll back" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_rollback_denied_with_only_one_revision(runbook):
    """argocd_rollback needs at least 2 revisions — only 1 → denied."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(return_value={"healthy": False, "error_rate_pct": 50})

    argocd_mock = AsyncMock()
    argocd_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    argocd_mock.get_deployment_history = AsyncMock(return_value=[{"id": 1}])

    adapters = {"traffic_api": traffic_mock, "argocd": argocd_mock}
    guard = PolicyGuard(runbook, adapters)
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert not decision.allowed
    assert "cannot roll back" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_rollback_allowed_with_sufficient_history(runbook):
    """argocd_rollback with 2 revisions, unhealthy service, reachable Argo CD → allowed."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(return_value={"healthy": False, "error_rate_pct": 50})

    argocd_mock = AsyncMock()
    argocd_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    argocd_mock.get_deployment_history = AsyncMock(return_value=[{"id": 1}, {"id": 2}])

    adapters = {"traffic_api": traffic_mock, "argocd": argocd_mock}
    guard = PolicyGuard(runbook, adapters)
    event = _make_argocd_event()
    inv = _make_investigation(event, "argocd_rollback")

    decision = await guard.evaluate(inv, "argocd_rollback")

    assert decision.allowed, f"Expected allowed: {decision.denial_reason}"


# ═══════════════════════════════════════════════════════════════════════════════
# 9. PIPELINE STATE PRECONDITION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_jenkins_rebuild_denied_when_job_is_building(runbook):
    """Jenkins rebuild must be denied if the job is currently BUILDING."""
    jenkins_mock = AsyncMock()
    jenkins_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    jenkins_mock.get_job_state = AsyncMock(return_value="BUILDING")

    adapters = {"jenkins": jenkins_mock}
    guard = PolicyGuard(runbook, adapters)

    event = FailureEvent(
        system=SystemName.JENKINS,
        failure_type=FailureType.JENKINS_FAILURE,
        external_id="job#1",
        title="Jenkins failed",
        details={"job_name": "my-job", "run_attempt": 1},
    )
    inv = _make_investigation(event, "jenkins_rebuild")

    decision = await guard.evaluate(inv, "jenkins_rebuild")

    assert not decision.allowed
    assert "building" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_jenkins_rebuild_denied_when_job_is_success(runbook):
    """Jenkins rebuild must be denied if the job is currently SUCCESS (no need to rebuild)."""
    jenkins_mock = AsyncMock()
    jenkins_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    jenkins_mock.get_job_state = AsyncMock(return_value="SUCCESS")

    adapters = {"jenkins": jenkins_mock}
    guard = PolicyGuard(runbook, adapters)

    event = FailureEvent(
        system=SystemName.JENKINS,
        failure_type=FailureType.JENKINS_FAILURE,
        external_id="job#1",
        title="Jenkins failed",
        details={"job_name": "my-job", "run_attempt": 1},
    )
    inv = _make_investigation(event, "jenkins_rebuild")

    decision = await guard.evaluate(inv, "jenkins_rebuild")

    assert not decision.allowed


@pytest.mark.asyncio
async def test_airflow_clear_denied_when_task_is_running(runbook):
    """airflow_clear_task must be denied if the task is currently running."""
    traffic_mock = AsyncMock()
    traffic_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    traffic_mock.check_health = AsyncMock(
        return_value={"healthy": True, "error_rate_pct": 0.1}
    )
    airflow_mock = AsyncMock()
    airflow_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    airflow_mock.get_task_state = AsyncMock(return_value="running")

    adapters = {"traffic_api": traffic_mock, "airflow": airflow_mock}
    guard = PolicyGuard(runbook, adapters)
    event = _make_airflow_event()
    inv = _make_investigation(event, "airflow_clear_task")

    decision = await guard.evaluate(inv, "airflow_clear_task")

    assert not decision.allowed


# ═══════════════════════════════════════════════════════════════════════════════
# 10. TIME WINDOW PRECONDITION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_time_window_outside_hours_denied(runbook):
    """Action with time_window precondition must be denied outside allowed hours."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "action_with_time_window")

    # Patch datetime to return 23:00 UTC (outside business hours 8-17)
    mock_now = datetime(2026, 11, 28, 23, 0, 0, tzinfo=timezone.utc)
    with patch("cicd_agent.guardrails.policy_guard.datetime") as mock_dt:
        mock_dt.now.return_value = mock_now
        mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
        decision = await guard.evaluate(inv, "action_with_time_window")

    assert not decision.allowed
    assert "outside the allowed window" in decision.denial_reason.lower()


@pytest.mark.asyncio
async def test_time_window_inside_hours_allowed(runbook):
    """Action with time_window precondition must be allowed during business hours."""
    guard = PolicyGuard(runbook, {})
    event = _make_github_event()
    inv = _make_investigation(event, "action_with_time_window")

    mock_now = datetime(2026, 11, 28, 10, 0, 0, tzinfo=timezone.utc)
    with patch("cicd_agent.guardrails.policy_guard.datetime") as mock_dt:
        mock_dt.now.return_value = mock_now
        mock_dt.side_effect = lambda *a, **kw: datetime(*a, **kw)
        decision = await guard.evaluate(inv, "action_with_time_window")

    assert decision.allowed, f"Expected allowed: {decision.denial_reason}"


# ═══════════════════════════════════════════════════════════════════════════════
# 11. RUNBOOK VALIDATOR
# ═══════════════════════════════════════════════════════════════════════════════


def test_runbook_validator_catches_medium_risk_auto_approval():
    """medium risk + auto approval should be flagged by the validator."""
    from cicd_agent.guardrails.runbook_validator import validate_runbook

    data = {
        "version": "1.0",
        "actions": [{
            "id": "unsafe_action",
            "description": "Should require human approval.",
            "applies_to": ["bad_deployment"],
            "risk_level": "medium",
            "approval_mode": "auto",  # WRONG — medium risk needs human
            "max_attempts": 1,
            "preconditions": [],
        }],
    }

    errors = validate_runbook(data)
    assert any("human" in e.lower() for e in errors), f"Expected human-approval error, got: {errors}"


def test_runbook_validator_catches_missing_precondition_type():
    """A precondition without 'type' must be caught."""
    from cicd_agent.guardrails.runbook_validator import validate_runbook

    data = {
        "version": "1.0",
        "actions": [{
            "id": "test_action",
            "description": "Test.",
            "applies_to": ["github_actions_failure"],
            "risk_level": "low",
            "approval_mode": "auto",
            "max_attempts": 1,
            "preconditions": [
                {"description": "Missing type field."}  # no 'type'
            ],
        }],
    }

    errors = validate_runbook(data)
    assert any("type" in e.lower() for e in errors)


def test_runbook_validator_catches_duplicate_ids():
    """Duplicate action IDs must be caught."""
    from cicd_agent.guardrails.runbook_validator import validate_runbook

    action = {
        "id": "same_id",
        "description": "X",
        "applies_to": ["github_actions_failure"],
        "risk_level": "low",
        "approval_mode": "auto",
        "max_attempts": 1,
        "preconditions": [],
    }
    data = {"version": "1.0", "actions": [action, dict(action)]}

    errors = validate_runbook(data)
    assert any("duplicate" in e.lower() for e in errors)


def test_runbook_validator_accepts_valid_runbook():
    """The main runbook.yaml must pass validation without errors."""
    import yaml
    from cicd_agent.guardrails.runbook_validator import validate_runbook

    runbook_path = Path(__file__).parent.parent / "runbook.yaml"
    with open(runbook_path) as f:
        data = yaml.safe_load(f)

    errors = validate_runbook(data)
    assert errors == [], f"Main runbook.yaml has validation errors:\n" + "\n".join(errors)


# ═══════════════════════════════════════════════════════════════════════════════
# 12. FAIL-CLOSED ON EXCEPTION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_exception_in_precondition_check_denies(runbook):
    """An exception during any precondition check must deny the action (fail-closed)."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(side_effect=RuntimeError("Network error"))
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed
    assert "fail closed" in decision.denial_reason.lower() or "fail-closed" in decision.denial_reason.lower()


# ═══════════════════════════════════════════════════════════════════════════════
# 13. PRECONDITION AUDIT TRAIL
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_precondition_results_recorded_on_denial(runbook):
    """When denied at a precondition, all evaluated precondition results are recorded."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["src/main.py"])  # code file — will deny
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert not decision.allowed
    # precondition_results should include the ones evaluated before denial
    assert len(decision.precondition_results) >= 2  # run_attempt_limit + files_changed
    types = [r["type"] for r in decision.precondition_results]
    assert "run_attempt_limit" in types
    assert "files_changed" in types


@pytest.mark.asyncio
async def test_all_precondition_results_recorded_on_allow(runbook):
    """When allowed, ALL precondition results must be recorded."""
    github_mock = AsyncMock()
    github_mock.check_connectivity = AsyncMock(return_value=_reachable_mock())
    github_mock.get_changed_files = AsyncMock(return_value=["README.md"])
    adapters = {"github_actions": github_mock}

    guard = PolicyGuard(runbook, adapters)
    event = _make_github_event(run_attempt=1)
    inv = _make_investigation(event, "github_rerun_failed_jobs")

    decision = await guard.evaluate(inv, "github_rerun_failed_jobs")

    assert decision.allowed
    assert len(decision.precondition_results) == 3  # run_attempt_limit + files_changed + service_health
    assert all(r["passed"] for r in decision.precondition_results)


# ═══════════════════════════════════════════════════════════════════════════════
# 14. ESCALATION ACTION (always allowed, no preconditions)
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_escalation_always_allowed_for_code_defect(runbook):
    """escalate_to_commit_author must always be allowed for code_defect failures."""
    guard = PolicyGuard(runbook, {})
    event = FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.CODE_DEFECT,
        external_id="run-200",
        title="Code defect",
        details={"run_attempt": 1},
    )
    inv = Investigation(
        failure_event=event,
        root_cause_summary="Code defect",
        is_transient=False,
        is_code_defect=True,
        proposed_action_id="escalate_to_commit_author",
        reasoning="Commit changed business logic.",
    )

    decision = await guard.evaluate(inv, "escalate_to_commit_author")

    assert decision.allowed


@pytest.mark.asyncio
async def test_escalation_allowed_for_bad_deployment(runbook):
    """escalate_to_commit_author must be available for bad_deployment too."""
    guard = PolicyGuard(runbook, {})
    event = _make_argocd_event()
    inv = _make_investigation(event, "escalate_to_commit_author")

    decision = await guard.evaluate(inv, "escalate_to_commit_author")

    assert decision.allowed
