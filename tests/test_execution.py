"""
Execution and validation tests — Milestone 4 / Deliverable D4.

Covers:
- Dry-run: execution is logged, incident resolved, nothing changed
- Execute success → validation polling → incident resolved
- Execute success → validation fails all polls → incident escalated
- Execute failure → incident escalated immediately
- Approval required → approved → executed → validated → resolved
- Approval required → declined → escalated, no execution
- Validation polling retries the correct number of times
- Downstream incident (Jenkins) is not acted on before root cause (Argo CD) is resolved
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from cicd_agent.agent.validator import ValidationConfig, Validator
from cicd_agent.models import (
    FailureEvent,
    FailureType,
    SystemName,
)

# ── Shared runbook ────────────────────────────────────────────────────────────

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
    follow_up: [revert_issue]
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

  - id: jenkins_rebuild
    description: Trigger Jenkins build.
    applies_to: [jenkins_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: service_health
        target: jenkins
        description: "Jenkins must be reachable."
      - type: service_health
        target: traffic_api
        require_healthy: true
        description: "Smoke checks need a healthy traffic-api."
      - type: pipeline_state
        target: jenkins
        allowed_states: [FAILURE, UNSTABLE]
        description: "Job must be failing."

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
        description: "Upstream must be healthy."
      - type: service_health
        target: airflow
        description: "Airflow must be reachable."
      - type: pipeline_state
        target: airflow
        allowed_states: [failed, upstream_failed]
        description: "Task must be in failed state."

  - id: escalate_to_commit_author
    description: Escalate to commit author.
    applies_to: [code_defect, github_actions_failure, bad_deployment, jenkins_failure, airflow_task_failure, unknown]
    kind: escalate
    risk_level: low
    approval_mode: auto
    max_attempts: 1
    preconditions: []
"""


def _make_runbook(tmp_path: Path):
    from cicd_agent.guardrails.runbook import RunbookLoader
    p = tmp_path / "runbook.yaml"
    p.write_text(RUNBOOK_YAML)
    return RunbookLoader(p)


def _write_state(state_dir: Path, states: list[dict]) -> None:
    state_dir.mkdir(exist_ok=True)
    for i, state in enumerate(states):
        (state_dir / f"state_{i:02d}.json").write_text(json.dumps(state))


def _reachable():
    return MagicMock(reachable=True, latency_ms=5.0, error=None)


def _unreachable():
    return MagicMock(reachable=False, latency_ms=None, error="ECONNREFUSED")


async def _run_orchestrator(
    runbook, adapters, memory_path, audit_path,
    execute=False, approval_approved=True,
    validation_config=None,
):
    from cicd_agent.agent.orchestrator import Orchestrator
    from cicd_agent.agent.validator import ValidationConfig
    from cicd_agent.guardrails.policy_guard import PolicyGuard
    from cicd_agent.memory.audit_trail import AuditTrail
    from cicd_agent.memory.failure_memory import FailureMemory
    from cicd_agent.models import ApprovalResponse
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
    from run_scenarios import StubInvestigator

    approval_mock = AsyncMock()
    approval_mock.request = AsyncMock(
        return_value=ApprovalResponse(
            approved=approval_approved,
            approver="test-operator",
            reason="approved" if approval_approved else "declined for test",
        )
    )

    guard = PolicyGuard(runbook, adapters)
    memory = FailureMemory(memory_path)
    audit = AuditTrail(audit_path)
    investigator = StubInvestigator(runbook)
    cfg = validation_config or ValidationConfig(max_attempts=3, base_interval_s=0.0, max_interval_s=0.0)

    orch = Orchestrator(
        adapters=adapters,
        investigator=investigator,
        runbook=runbook,
        policy_guard=guard,
        approval_channel=approval_mock,
        memory=memory,
        audit=audit,
        execute=execute,
        validation_config=cfg,
    )
    return await orch.run(), approval_mock


# ═══════════════════════════════════════════════════════════════════════════════
# 1. DRY-RUN BEHAVIOUR
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_dry_run_resolves_without_executing(tmp_path):
    """In dry-run mode the incident resolves and execute_action is called with dry_run=True."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-dryrun-001",
        "title": "CI failed",
        "details": {"run_id": "run-dryrun-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "commit_author": "dev",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        adapter = MockAdapter(SystemName.GITHUB_ACTIONS, state_dir)
        # Spy on execute_action
        original_execute = adapter.execute_action
        execute_calls = []
        async def spy_execute(action_id, params, dry_run=True):
            execute_calls.append({"action_id": action_id, "dry_run": dry_run})
            return await original_execute(action_id, params, dry_run=dry_run)
        adapter.execute_action = spy_execute

        adapters = {
            "github_actions": adapter,
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=False,  # dry-run
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.status.value == "resolved"
    assert inc.execution is not None
    assert inc.execution.dry_run is True
    assert len(execute_calls) == 1
    assert execute_calls[0]["dry_run"] is True
    # Validation should NOT be called in dry-run
    assert inc.validation is None


# ═══════════════════════════════════════════════════════════════════════════════
# 2. EXECUTE SUCCESS → VALIDATION PASS → RESOLVED
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_execute_success_then_validates_resolved(tmp_path):
    """When execute=True and validation returns healthy, incident is RESOLVED."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-exec-001",
        "title": "CI failed",
        "details": {"run_id": "run-exec-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "commit_author": "dev",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        adapter = MockAdapter(SystemName.GITHUB_ACTIONS, state_dir)
        # validate_fix always returns healthy (default mock behaviour)
        adapters = {
            "github_actions": adapter,
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,  # real execution
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.status.value == "resolved"
    assert inc.execution is not None
    assert inc.execution.dry_run is False
    assert inc.execution.success is True
    assert inc.validation is not None
    assert inc.validation.validated is True


# ═══════════════════════════════════════════════════════════════════════════════
# 3. EXECUTE SUCCESS → VALIDATION FAILS → ESCALATED
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_execute_success_but_validation_fails_escalates(tmp_path):
    """Execution succeeds but system never becomes healthy — incident escalates."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-noval-001",
        "title": "CI still failing",
        "details": {"run_id": "run-noval-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        adapter = MockAdapter(SystemName.GITHUB_ACTIONS, state_dir)
        # Override validate_fix to always return unhealthy
        adapter.validate_fix = AsyncMock(
            return_value={"healthy": False, "state": "failure", "conclusion": "failure"}
        )
        adapters = {
            "github_actions": adapter,
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        cfg = ValidationConfig(max_attempts=2, base_interval_s=0.0, max_interval_s=0.0)
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
            validation_config=cfg,
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.status.value == "escalated"
    assert inc.execution.success is True  # execution succeeded
    assert inc.validation is not None
    assert inc.validation.validated is False  # but validation failed


# ═══════════════════════════════════════════════════════════════════════════════
# 4. EXECUTE FAILURE → ESCALATED IMMEDIATELY
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_execute_failure_escalates_without_validation(tmp_path):
    """When execution returns success=False, incident is escalated without polling."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-execfail-001",
        "title": "CI failed",
        "details": {"run_id": "run-execfail-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        adapter = MockAdapter(SystemName.GITHUB_ACTIONS, state_dir)
        # Override execute_action to return failure
        adapter.execute_action = AsyncMock(
            return_value={"success": False, "error": "API rate limit exceeded"}
        )
        validate_calls = []
        original_validate = adapter.validate_fix
        async def spy_validate(event):
            validate_calls.append(event)
            return await original_validate(event)
        adapter.validate_fix = spy_validate

        adapters = {
            "github_actions": adapter,
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.status.value == "escalated"
    assert inc.execution.success is False
    # validate_fix must NOT have been called
    assert len(validate_calls) == 0


# ═══════════════════════════════════════════════════════════════════════════════
# 5. APPROVAL → EXECUTE → VALIDATE → RESOLVED
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_approval_then_execute_then_validate_resolved(tmp_path):
    """Full happy path: medium-risk action approved, executed, validated, resolved."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "argocd",
        "failure_type": "bad_deployment",
        "external_id": "traffic-api",
        "title": "Argo CD app degraded",
        "details": {"app_name": "traffic-api"},
        "deployment_history": [{"id": 1}, {"id": 2}],
        "service_health": {"healthy": False, "error_rate_pct": 50.0},
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        argocd = MockAdapter(SystemName.ARGOCD, state_dir)
        traffic = MockAdapter(SystemName.TRAFFIC_API, state_dir)
        github = MockAdapter(SystemName.GITHUB_ACTIONS, state_dir)

        # After rollback, service becomes healthy
        argocd.validate_fix = AsyncMock(
            return_value={"healthy": True, "state": "Healthy", "health_status": "Healthy"}
        )

        adapters = {
            "argocd": argocd,
            "traffic_api": traffic,
            "github_actions": github,
        }
        runbook = _make_runbook(tmp_path)
        incidents, approval_mock = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
            approval_approved=True,
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    # Approval must have been sought
    approval_mock.request.assert_called_once()
    assert inc.approval is not None
    assert inc.approval.approved is True
    # Execution happened
    assert inc.execution is not None
    assert inc.execution.dry_run is False
    assert inc.execution.success is True
    # Validation confirmed green
    assert inc.validation is not None
    assert inc.validation.validated is True
    # Incident resolved
    assert inc.status.value == "resolved"


# ═══════════════════════════════════════════════════════════════════════════════
# 6. APPROVAL DECLINED → ESCALATED, NO EXECUTION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_approval_declined_escalates_without_executing(tmp_path):
    """When human declines, the incident escalates and execute_action is never called."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "argocd",
        "failure_type": "bad_deployment",
        "external_id": "traffic-api-declined",
        "title": "Argo CD app degraded",
        "details": {"app_name": "traffic-api-declined"},
        "deployment_history": [{"id": 1}, {"id": 2}],
        "service_health": {"healthy": False, "error_rate_pct": 60.0},
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        argocd = MockAdapter(SystemName.ARGOCD, state_dir)
        execute_calls = []
        async def spy_execute(action_id, params, dry_run=True):
            execute_calls.append(action_id)
            return {"success": True, "dry_run": dry_run, "message": "executed"}
        argocd.execute_action = spy_execute

        adapters = {
            "argocd": argocd,
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, approval_mock = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
            approval_approved=False,  # human declines
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    inc = incidents[0]
    approval_mock.request.assert_called_once()
    assert inc.approval.approved is False
    assert inc.status.value == "escalated"
    # execute_action must NOT have been called
    assert len(execute_calls) == 0
    # validation must NOT exist
    assert inc.validation is None


# ═══════════════════════════════════════════════════════════════════════════════
# 7. VALIDATION POLLING — RETRY COUNT
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_validator_polls_until_healthy():
    """Validator polls multiple times and stops at the first healthy response."""
    event = FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.GITHUB_ACTIONS_FAILURE,
        external_id="run-99",
        title="CI failed",
        details={},
    )

    # Return unhealthy for first 2 polls, healthy on 3rd
    poll_responses = [
        {"healthy": False, "state": "failure"},
        {"healthy": False, "state": "failure"},
        {"healthy": True, "state": "success"},
    ]
    adapter_mock = AsyncMock()
    adapter_mock.validate_fix = AsyncMock(side_effect=poll_responses)

    cfg = ValidationConfig(max_attempts=5, base_interval_s=0.0, max_interval_s=0.0)
    validator = Validator(adapter_mock, cfg)

    result, history = await validator.wait_for_green(event)

    assert result.validated is True
    assert len(history) == 3  # stopped after 3rd poll
    assert adapter_mock.validate_fix.call_count == 3


@pytest.mark.asyncio
async def test_validator_exhausts_all_attempts_when_never_healthy():
    """Validator runs all max_attempts polls and returns not-validated."""
    event = FailureEvent(
        system=SystemName.JENKINS,
        failure_type=FailureType.JENKINS_FAILURE,
        external_id="job#1",
        title="Build failed",
        details={},
    )

    adapter_mock = AsyncMock()
    adapter_mock.validate_fix = AsyncMock(
        return_value={"healthy": False, "state": "FAILURE"}
    )

    cfg = ValidationConfig(max_attempts=4, base_interval_s=0.0, max_interval_s=0.0)
    validator = Validator(adapter_mock, cfg)

    result, history = await validator.wait_for_green(event)

    assert result.validated is False
    assert len(history) == 4
    assert adapter_mock.validate_fix.call_count == 4


@pytest.mark.asyncio
async def test_validator_first_poll_healthy():
    """Validator stops immediately if the first poll returns healthy."""
    event = FailureEvent(
        system=SystemName.AIRFLOW,
        failure_type=FailureType.AIRFLOW_TASK_FAILURE,
        external_id="dag/run/task",
        title="Task failed",
        details={},
    )

    adapter_mock = AsyncMock()
    adapter_mock.validate_fix = AsyncMock(
        return_value={"healthy": True, "state": "success"}
    )

    cfg = ValidationConfig(max_attempts=10, base_interval_s=0.0, max_interval_s=0.0)
    validator = Validator(adapter_mock, cfg)

    result, history = await validator.wait_for_green(event)

    assert result.validated is True
    assert len(history) == 1
    assert adapter_mock.validate_fix.call_count == 1


# ═══════════════════════════════════════════════════════════════════════════════
# 8. EXECUTION IS IDEMPOTENT — MEMORY DEDUPLICATION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_second_run_skips_already_resolved_incident(tmp_path):
    """An incident resolved on the first run is skipped on the second run."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-idem-001",
        "title": "CI failed",
        "details": {"run_id": "run-idem-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.utils.id_generator import make_incident_id
        from cicd_agent.memory.failure_memory import FailureMemory

        # Pre-populate memory as if the incident was already resolved
        memory = FailureMemory(tmp_path / "mem.json")
        inc_id = make_incident_id("github_actions", "run-idem-001")
        memory.mark_handled(inc_id, "resolved", "github_rerun_failed_jobs")

        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
        )
    finally:
        os.chdir(orig)

    assert len(incidents) == 1
    assert incidents[0].status.value == "skipped"


# ═══════════════════════════════════════════════════════════════════════════════
# 9. AUDIT TRAIL — EXECUTION AND VALIDATION EVENTS RECORDED
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_audit_trail_records_execution_and_validation(tmp_path):
    """After a successful execution+validation, the audit trail contains both events."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-audit-001",
        "title": "CI failed",
        "details": {"run_id": "run-audit-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs"},
        "commit_sha": "abc",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        audit_dir = tmp_path / "audit"
        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", audit_dir,
            execute=True,
        )
    finally:
        os.chdir(orig)

    # Read audit files
    audit_files = list(audit_dir.glob("*.jsonl"))
    assert len(audit_files) == 1

    events_recorded = []
    for line in audit_files[0].read_text().strip().split("\n"):
        if line.strip():
            events_recorded.append(json.loads(line)["event_type"])

    assert "DETECTION" in events_recorded
    assert "INVESTIGATION" in events_recorded
    assert "POLICY_DECISION" in events_recorded
    assert "EXECUTION" in events_recorded
    assert "VALIDATION" in events_recorded


# ═══════════════════════════════════════════════════════════════════════════════
# 10. FULL SCENARIO: BAD DEPLOYMENT CASCADE WITH EXECUTION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_bad_deployment_full_execution_sequence(tmp_path):
    """
    Spec Section 7, bad deployment cascade, with execution enabled:
    1. Rollback after approval, confirmed by the live health probe, plus a revert follow-up issue.
    2. Jenkins rebuild, allowed only because the rollback made traffic-api healthy again.
    3. Airflow task cleared, for the same reason.
    """
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [
        {
            "system": "argocd",
            "failure_type": "bad_deployment",
            "external_id": "traffic-api-full",
            "title": "Argo CD app 'traffic-api' is Degraded",
            "details": {"app_name": "traffic-api-full"},
            "deployment_history": [{"id": 1}, {"id": 2}],
            "service_health": {"healthy": False, "error_rate_pct": 45.0},
        },
        {
            "system": "jenkins",
            "failure_type": "jenkins_failure",
            "external_id": "smoke-full#42",
            "title": "Jenkins smoke-check failed",
            "details": {"job_name": "smoke-check-full", "build_number": 42, "result": "FAILURE"},
            "log_tail": "GET /health → HTTP 500",
            "is_downstream_of": "traffic-api-full",
        },
        {
            "system": "airflow",
            "failure_type": "airflow_task_failure",
            "external_id": "dag/run_1/fetch",
            "title": "Airflow task 'fetch' failed",
            "details": {
                "dag_id": "my_dag", "run_id": "run_1", "task_id": "fetch",
                "state": "failed",
            },
            "log_tail": "HTTPError: 500",
            "is_downstream_of": "traffic-api-full",
        },
    ])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import build_mock_adapters

        # One shared MockWorld, so the rollback is visible to the traffic_api health probe.
        adapters = build_mock_adapters(state_dir)
        runbook = _make_runbook(tmp_path)
        incidents, approval_mock = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
            approval_approved=True,
        )
    finally:
        os.chdir(orig)

    # Root cause is handled first.
    assert incidents[0].failure_event.system.value == "argocd"

    # 1. Rollback: approved, executed, validated, and a revert follow-up raised.
    argocd_inc = next(i for i in incidents if i.failure_event.system.value == "argocd")
    assert argocd_inc.status.value == "resolved"
    assert argocd_inc.approval.approved is True
    assert argocd_inc.execution.success is True
    assert argocd_inc.validation.validated is True
    assert argocd_inc.follow_up_issue_url

    # 2. Jenkins rebuild runs after the rollback, because traffic-api is healthy again.
    jenkins_inc = next(i for i in incidents if i.failure_event.system.value == "jenkins")
    assert jenkins_inc.policy_decision.allowed is True
    assert jenkins_inc.execution.action_id == "jenkins_rebuild"
    assert jenkins_inc.status.value == "resolved"

    # 3. Airflow task is cleared and confirmed.
    airflow_inc = next(i for i in incidents if i.failure_event.system.value == "airflow")
    assert airflow_inc.policy_decision.allowed is True
    assert airflow_inc.execution.action_id == "airflow_clear_task"
    assert airflow_inc.status.value == "resolved"


# ═══════════════════════════════════════════════════════════════════════════════
# 11. MEMORY LEARNING — FIX IS RECORDED AFTER RESOLUTION
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_memory_records_successful_fix(tmp_path):
    """After an incident is resolved, the failure signature is learned in memory."""
    state_dir = tmp_path / ".scenario_state"
    _write_state(state_dir, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-learn-001",
        "title": "CI failed",
        "details": {"run_id": "run-learn-001", "run_attempt": 1, "workflow_name": "CI-learn", "branch": "docs"},
        "commit_sha": "abc",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os; orig = os.getcwd(); os.chdir(tmp_path)
    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.memory.failure_memory import FailureMemory
        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        await _run_orchestrator(
            runbook, adapters,
            tmp_path / "mem.json", tmp_path / "audit",
            execute=True,
        )

        # Check memory was updated
        memory = FailureMemory(tmp_path / "mem.json")
        sig = FailureMemory.make_signature(
            "github_actions", "github_actions_failure", "CI-learn"
        )
        learned = memory.recall(sig)
    finally:
        os.chdir(orig)

    assert learned is not None
    assert learned["action_id"] == "github_rerun_failed_jobs"
    assert learned["success_count"] >= 1
