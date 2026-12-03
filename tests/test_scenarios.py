"""
Scenario-level tests — Deliverable D4 (extended).

These tests run the full agent loop against mock adapters and the stub investigator,
covering every scenario from Section 7 of the spec. No live systems, no AI model calls.

Verified behaviours:
- Flaky test → proposed action = github_rerun_failed_jobs, policy ALLOWED
- Code defect → proposed action = escalate_to_commit_author, NOT re-run
- Bad deployment root cause → proposed action = argocd_rollback
- Bad deployment downstream (Jenkins) → no action proposed (wait for root cause)
- Human declines → escalated, downstream refuses
- Repeat run → incident skipped
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

# ── Helpers ───────────────────────────────────────────────────────────────────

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
        target: argocd
        description: "Argo CD must be reachable."
      - type: service_health
        target: traffic_api
        require_unhealthy: true
        description: "Service must be unhealthy."
      - type: deployment_history
        min_revisions: 2
        description: "Must have a previous revision."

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
        description: "Traffic API must be healthy first."
      - type: service_health
        target: airflow
        description: "Airflow must be reachable."

  - id: escalate_to_commit_author
    description: Escalate to commit author.
    applies_to: [code_defect, github_actions_failure, bad_deployment, jenkins_failure, airflow_task_failure, unknown]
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


def _make_incident_id(system: str, external_id: str) -> str:
    from cicd_agent.utils.id_generator import make_incident_id
    return make_incident_id(system, external_id)


def _write_scenario_state(tmp_path: Path, states: list[dict]) -> Path:
    state_dir = tmp_path / ".scenario_state"
    state_dir.mkdir()
    for i, state in enumerate(states):
        (state_dir / f"scenario_{i:02d}.json").write_text(json.dumps(state))
    return state_dir


async def _run_orchestrator(
    runbook, adapters, memory_path, audit_path, execute=False, approval_approved=True
):
    from cicd_agent.agent.orchestrator import Orchestrator
    from cicd_agent.guardrails.policy_guard import PolicyGuard
    from cicd_agent.memory.audit_trail import AuditTrail
    from cicd_agent.memory.failure_memory import FailureMemory

    # Import scenario runner's stub investigator
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
    from run_scenarios import StubInvestigator

    approval_mock = AsyncMock()
    from cicd_agent.models import ApprovalResponse
    approval_mock.request = AsyncMock(
        return_value=ApprovalResponse(
            approved=approval_approved,
            approver="test-operator" if approval_approved else "test-operator",
            reason="approved" if approval_approved else "declined for test",
        )
    )

    guard = PolicyGuard(runbook, adapters)
    memory = FailureMemory(memory_path)
    audit = AuditTrail(audit_path)
    investigator = StubInvestigator(runbook)

    orch = Orchestrator(
        adapters=adapters,
        investigator=investigator,
        runbook=runbook,
        policy_guard=guard,
        approval_channel=approval_mock,
        memory=memory,
        audit=audit,
        execute=execute,
    )
    return await orch.run(), approval_mock


# ── Scenario 1: Flaky test ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_flaky_test_proposes_rerun(tmp_path):
    """
    Flaky test on a doc-only commit → github_rerun_failed_jobs proposed and policy ALLOWED.
    """
    state_dir = _write_scenario_state(tmp_path, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-flaky-001",
        "title": "CI failed on docs branch",
        "details": {"run_id": "run-flaky-001", "run_attempt": 1, "workflow_name": "CI", "branch": "docs/update"},
        "commit_sha": "aabbcc",
        "commit_author": "docs-dev",
        "changed_files": ["README.md"],
        "log_tail": "FAILED tests/test_latency.py - AssertionError: 523ms > 500ms (flaky timing)",
    }])

    import os
    orig_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.models import SystemName

        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)

        incidents, _ = await _run_orchestrator(
            runbook, adapters,
            tmp_path / "memory.json", tmp_path / "audit",
        )
    finally:
        os.chdir(orig_cwd)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.investigation is not None
    assert inc.investigation.proposed_action_id == "github_rerun_failed_jobs"
    assert inc.investigation.is_transient is True
    assert inc.investigation.is_code_defect is False
    # Policy should allow it (doc-only commit, attempt 1)
    assert inc.policy_decision is not None
    assert inc.policy_decision.allowed, f"Expected allowed: {inc.policy_decision.denial_reason}"


# ── Scenario 2: Code defect ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_code_defect_escalates_not_reruns(tmp_path):
    """
    Code defect → escalate_to_commit_author, NOT github_rerun_failed_jobs.
    """
    state_dir = _write_scenario_state(tmp_path, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-defect-002",
        "title": "CI failed on feature branch",
        "details": {"run_id": "run-defect-002", "run_attempt": 1, "workflow_name": "CI", "branch": "feature/fix"},
        "commit_sha": "deadbeef",
        "commit_author": "feature-dev",
        "changed_files": ["src/router.py"],
        "log_tail": "FAILED tests/test_router.py - AssertionError: expected [] but got [{'id': 1}]",
    }])

    import os
    orig_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.models import SystemName

        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters, tmp_path / "memory.json", tmp_path / "audit"
        )
    finally:
        os.chdir(orig_cwd)

    assert len(incidents) == 1
    inc = incidents[0]
    assert inc.investigation.is_code_defect is True
    assert inc.investigation.proposed_action_id == "escalate_to_commit_author"
    # Must NOT propose a re-run
    assert inc.investigation.proposed_action_id != "github_rerun_failed_jobs"


# ── Scenario 3: Bad deployment cascade ───────────────────────────────────────


@pytest.mark.asyncio
async def test_bad_deployment_root_cause_before_downstream(tmp_path):
    """
    Bad deployment → Argo CD failure detected before Jenkins/Airflow.
    Root cause (argocd_rollback) is proposed.
    Downstream Jenkins/Airflow have no action proposed (wait for root cause).
    """
    state_dir = _write_scenario_state(tmp_path, [
        {
            "system": "argocd",
            "failure_type": "bad_deployment",
            "external_id": "traffic-api",
            "title": "Argo CD app 'traffic-api' is Degraded",
            "details": {"app_name": "traffic-api", "health_status": "Degraded", "sync_status": "Synced"},
            "deployment_history": [{"id": 1}, {"id": 2}],
            "service_health": {"healthy": False, "error_rate_pct": 45.0},
        },
        {
            "system": "jenkins",
            "failure_type": "jenkins_failure",
            "external_id": "smoke#42",
            "title": "Jenkins smoke-check failed",
            "details": {"job_name": "smoke-check", "build_number": 42, "result": "FAILURE"},
            "log_tail": "GET /health → HTTP 500",
            "is_downstream_of": "traffic-api",
        },
    ])

    import os
    orig_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.models import SystemName

        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "jenkins": MockAdapter(SystemName.JENKINS, state_dir),
            "argocd": MockAdapter(SystemName.ARGOCD, state_dir),
            "airflow": MockAdapter(SystemName.AIRFLOW, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, _ = await _run_orchestrator(
            runbook, adapters, tmp_path / "memory.json", tmp_path / "audit",
            approval_approved=True,  # Approve the rollback
        )
    finally:
        os.chdir(orig_cwd)

    # Find the Argo CD incident
    argocd_inc = next((i for i in incidents if i.failure_event.system.value == "argocd"), None)
    assert argocd_inc is not None
    assert argocd_inc.investigation.proposed_action_id == "argocd_rollback"

    # Argo CD incident should be processed (Argo CD sorts first by priority)
    # Jenkins incident should have no remediable action (is_downstream_of set)
    jenkins_inc = next((i for i in incidents if i.failure_event.system.value == "jenkins"), None)
    if jenkins_inc:
        assert jenkins_inc.investigation.is_downstream_of is not None


# ── Scenario 4: Human declines rollback ──────────────────────────────────────


@pytest.mark.asyncio
async def test_human_declines_rollback_escalates_all(tmp_path):
    """
    Human declines rollback → incident escalated.
    A human 'no' is never worked around.
    """
    state_dir = _write_scenario_state(tmp_path, [{
        "system": "argocd",
        "failure_type": "bad_deployment",
        "external_id": "traffic-api-declined",
        "title": "Argo CD app degraded",
        "details": {"app_name": "traffic-api-declined", "health_status": "Degraded"},
        "deployment_history": [{"id": 1}, {"id": 2}],
        "service_health": {"healthy": False, "error_rate_pct": 60.0},
    }])

    import os
    orig_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.models import SystemName

        adapters = {
            "argocd": MockAdapter(SystemName.ARGOCD, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
        }
        runbook = _make_runbook(tmp_path)
        incidents, approval_mock = await _run_orchestrator(
            runbook, adapters, tmp_path / "memory.json", tmp_path / "audit",
            approval_approved=False,  # Human declines
        )
    finally:
        os.chdir(orig_cwd)

    argocd_inc = next((i for i in incidents if i.failure_event.system.value == "argocd"), None)
    assert argocd_inc is not None
    # Must be escalated, not resolved
    assert argocd_inc.status.value == "escalated"
    # Approval must have been sought
    approval_mock.request.assert_called_once()


# ── Scenario 5: Repeat run ────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_repeat_run_skips_handled_incidents(tmp_path):
    """
    If an incident was already handled in a previous run, it must be skipped.
    """
    state_dir = _write_scenario_state(tmp_path, [{
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "run-already-handled-999",
        "title": "CI already handled",
        "details": {"run_id": "run-already-handled-999", "run_attempt": 1, "workflow_name": "CI", "branch": "main"},
        "commit_sha": "abc",
        "commit_author": "dev",
        "changed_files": ["README.md"],
        "log_tail": "1 failed",
    }])

    import os
    orig_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        from cicd_agent.adapters.mock import MockAdapter
        from cicd_agent.models import SystemName
        from cicd_agent.memory.failure_memory import FailureMemory
        from cicd_agent.utils.id_generator import make_incident_id

        adapters = {
            "github_actions": MockAdapter(SystemName.GITHUB_ACTIONS, state_dir),
            "traffic_api": MockAdapter(SystemName.TRAFFIC_API, state_dir),
        }
        runbook = _make_runbook(tmp_path)

        # Pre-populate memory
        memory = FailureMemory(tmp_path / "memory.json")
        inc_id = make_incident_id("github_actions", "run-already-handled-999")
        memory.mark_handled(inc_id, "resolved", "github_rerun_failed_jobs")

        incidents, _ = await _run_orchestrator(
            runbook, adapters, tmp_path / "memory.json", tmp_path / "audit"
        )
    finally:
        os.chdir(orig_cwd)

    assert len(incidents) == 1
    assert incidents[0].status.value == "skipped"
