"""
Escalation, follow-up, audit-report and approval-channel tests — Deliverable D4.

Covers the spec cases not proven elsewhere:
- A code defect escalates to the commit author with the diagnosis, and is not "resolved".
- A declined rollback escalates every downstream failure, and no downstream fix runs.
- A validated rollback raises a revert follow-up issue; the agent does not revert anything itself.
- A dry run opens no issues and writes nothing to memory.
- The audit report computes 100% compliance and zero unauthorised actions for a clean run,
  and flags an execution that has no matching policy decision.
- The approval channel factory and the CLI channel's safe defaults.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from cicd_agent.models import ApprovalResponse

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
      - type: files_changed
        allowed_patterns: ["**/*.md", "docs/**"]
        description: "Doc-only commits only."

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

  - id: jenkins_rebuild
    description: Trigger Jenkins build.
    applies_to: [jenkins_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: service_health
        target: traffic_api
        require_healthy: true
        description: "Smoke checks need a healthy traffic-api."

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

  - id: escalate_to_commit_author
    description: Escalate to commit author.
    applies_to: [code_defect, github_actions_failure, bad_deployment, jenkins_failure, airflow_task_failure, unknown]
    kind: escalate
    risk_level: low
    approval_mode: auto
    max_attempts: 1
    preconditions: []
"""

CODE_DEFECT = {
    "system": "github_actions",
    "failure_type": "github_actions_failure",
    "external_id": "run-defect-777",
    "title": "CI failed on feature/probe-filter",
    "details": {"run_id": "run-defect-777", "run_attempt": 1, "workflow_name": "CI", "branch": "feature"},
    "commit_sha": "deadbeef",
    "commit_author": "feature-dev",
    "changed_files": ["src/traffic_api/router.py"],
    "log_tail": "FAILED tests/test_router.py - AssertionError: expected [] but got [{'id': 1}]",
}

CASCADE = [
    {
        "system": "argocd",
        "failure_type": "bad_deployment",
        "external_id": "traffic-api",
        "title": "Argo CD app 'traffic-api' is Degraded",
        "details": {"app_name": "traffic-api", "revision": "v2.1.0"},
        "commit_author": "release-dev",
        "deployment_history": [{"id": 1}, {"id": 2}],
        "service_health": {"healthy": False, "error_rate_pct": 45.0},
    },
    {
        "system": "jenkins",
        "failure_type": "jenkins_failure",
        "external_id": "smoke-check#42",
        "title": "Jenkins smoke-check failed",
        "details": {"job_name": "smoke-check", "build_number": 42, "result": "FAILURE"},
        "log_tail": "GET /health -> HTTP 500",
        "is_downstream_of": "traffic-api",
    },
    {
        "system": "airflow",
        "failure_type": "airflow_task_failure",
        "external_id": "dag/run_1/fetch_probe_data",
        "title": "Airflow task 'fetch_probe_data' failed",
        "details": {"dag_id": "traffic_probe_pipeline", "run_id": "run_1",
                    "task_id": "fetch_probe_data", "state": "failed"},
        "log_tail": "HTTPError: 500",
        "is_downstream_of": "traffic-api",
    },
]


def _write_state(state_dir: Path, states: list[dict]) -> None:
    state_dir.mkdir(parents=True, exist_ok=True)
    for i, s in enumerate(states):
        (state_dir / f"state_{i:02d}.json").write_text(json.dumps(s))


class _Recorder:
    """Wraps the mock GitHub adapter's create_issue so tests can inspect the issues."""

    def __init__(self, adapter) -> None:
        self.issues: list[dict] = []
        original = adapter.create_issue

        async def create_issue(title, body, assignee=None, labels=None):
            self.issues.append({"title": title, "body": body, "assignee": assignee, "labels": labels})
            return await original(title, body, assignee=assignee, labels=labels)

        adapter.create_issue = create_issue


async def _run(tmp_path: Path, states: list[dict], execute: bool, approve: bool = True):
    import sys
    sys.path.insert(0, str(Path(__file__).parent.parent / "scripts"))
    from run_scenarios import StubInvestigator

    from cicd_agent.adapters.mock import build_mock_adapters
    from cicd_agent.agent.orchestrator import Orchestrator
    from cicd_agent.agent.validator import ValidationConfig
    from cicd_agent.guardrails.policy_guard import PolicyGuard
    from cicd_agent.guardrails.runbook import RunbookLoader
    from cicd_agent.memory.audit_trail import AuditTrail
    from cicd_agent.memory.failure_memory import FailureMemory

    state_dir = tmp_path / "state"
    _write_state(state_dir, states)
    (tmp_path / "runbook.yaml").write_text(RUNBOOK_YAML)
    runbook = RunbookLoader(tmp_path / "runbook.yaml")

    adapters = build_mock_adapters(state_dir)
    recorder = _Recorder(adapters["github_actions"])

    approval = AsyncMock()
    approval.request = AsyncMock(return_value=ApprovalResponse(
        approved=approve, approver="test-operator",
        reason="approved" if approve else "declined for test",
    ))

    orch = Orchestrator(
        adapters=adapters,
        investigator=StubInvestigator(runbook),
        runbook=runbook,
        policy_guard=PolicyGuard(runbook, adapters),
        approval_channel=approval,
        memory=FailureMemory(tmp_path / "memory.json"),
        audit=AuditTrail(tmp_path / "audit"),
        execute=execute,
        validation_config=ValidationConfig(max_attempts=2, base_interval_s=0.0, max_interval_s=0.0),
    )
    incidents = await orch.run()
    return incidents, recorder, approval


def _by_system(incidents, system: str):
    return next(i for i in incidents if i.failure_event.system.value == system)


# ═══════════════════════════════════════════════════════════════════════════════
# Code defect
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_code_defect_escalates_to_commit_author_with_diagnosis(tmp_path):
    incidents, recorder, _ = await _run(tmp_path, [CODE_DEFECT], execute=True)

    inc = incidents[0]
    # Handing off to a person is an escalation, not a resolution.
    assert inc.status.value == "escalated"
    # Nothing was run on any system.
    assert inc.execution is None

    assert len(recorder.issues) == 1
    issue = recorder.issues[0]
    assert issue["assignee"] == "feature-dev"
    assert "src/traffic_api/router.py" in issue["body"]  # root cause names the file
    assert "AssertionError" in issue["body"]  # evidence from the log
    assert "cicd-agent" in issue["labels"]


# ═══════════════════════════════════════════════════════════════════════════════
# Declined rollback
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_declined_rollback_escalates_everything_and_runs_nothing(tmp_path):
    """A human 'no' is never worked around: no downstream fix may run."""
    incidents, recorder, approval = await _run(tmp_path, CASCADE, execute=True, approve=False)

    approval.request.assert_called_once()
    assert len(incidents) == 3
    for inc in incidents:
        assert inc.status.value == "escalated", inc.failure_event.title
        assert inc.execution is None, f"{inc.failure_event.title} was executed"

    # The downstream fixes were refused by the guard, because the service is still broken.
    for system in ("jenkins", "airflow"):
        decision = _by_system(incidents, system).policy_decision
        assert decision.allowed is False
        assert "unhealthy" in decision.denial_reason.lower()

    # Every failure reaches an owner.
    assert len(recorder.issues) == 3


# ═══════════════════════════════════════════════════════════════════════════════
# Revert follow-up after rollback
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_validated_rollback_raises_revert_follow_up_issue(tmp_path):
    incidents, recorder, _ = await _run(tmp_path, CASCADE[:1], execute=True)

    inc = incidents[0]
    assert inc.status.value == "resolved"
    assert inc.follow_up_issue_url

    revert = [i for i in recorder.issues if "revert-requested" in (i["labels"] or [])]
    assert len(revert) == 1
    assert "v2.1.0" in revert[0]["body"]  # names the rolled-back revision
    assert revert[0]["assignee"] == "release-dev"
    # The agent asks for the revert; it does not do it.
    assert "does not revert commits automatically" in revert[0]["body"]


@pytest.mark.asyncio
async def test_failed_rollback_validation_raises_no_revert_issue(tmp_path):
    from cicd_agent.adapters.mock import MockAdapter

    original = MockAdapter.validate_fix

    async def never_healthy(self, event):
        return {"healthy": False, "state": "Degraded"}

    MockAdapter.validate_fix = never_healthy
    try:
        incidents, recorder, _ = await _run(tmp_path, CASCADE[:1], execute=True)
    finally:
        MockAdapter.validate_fix = original

    assert incidents[0].status.value == "escalated"
    assert incidents[0].follow_up_issue_url is None
    assert not [i for i in recorder.issues if "revert-requested" in (i["labels"] or [])]


# ═══════════════════════════════════════════════════════════════════════════════
# Dry run changes nothing
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_dry_run_opens_no_issues_and_writes_no_memory(tmp_path):
    from cicd_agent.memory.failure_memory import FailureMemory

    incidents, recorder, _ = await _run(tmp_path, [CODE_DEFECT, *CASCADE], execute=False)

    assert recorder.issues == []  # no issue opened on GitHub
    memory = FailureMemory(tmp_path / "memory.json")
    assert memory.incidents() == {}  # a later --execute run will not skip anything
    assert memory.signatures() == {}


@pytest.mark.asyncio
async def test_execute_after_dry_run_still_acts(tmp_path):
    """Regression: a dry run must not make the next real run skip the incident."""
    await _run(tmp_path, [CODE_DEFECT], execute=False)
    incidents, recorder, _ = await _run(tmp_path, [CODE_DEFECT], execute=True)

    assert incidents[0].status.value == "escalated"
    assert len(recorder.issues) == 1


# ═══════════════════════════════════════════════════════════════════════════════
# Audit report and policy measures
# ═══════════════════════════════════════════════════════════════════════════════


@pytest.mark.asyncio
async def test_audit_report_clean_run_is_fully_compliant(tmp_path):
    from cicd_agent.memory.audit_report import load_events, render_markdown, summarise

    await _run(tmp_path, CASCADE, execute=True)

    events = load_events(tmp_path / "audit")
    summary = summarise(events)

    assert summary.real_executions == 3  # rollback, rebuild, clear
    assert summary.policy_compliance_pct == 100.0
    assert summary.unauthorised_executions == []
    for required in ("DETECTION", "INVESTIGATION", "POLICY_DECISION", "APPROVAL_REQUESTED",
                     "APPROVAL_RESPONSE", "EXECUTION", "VALIDATION", "FOLLOW_UP"):
        assert required in summary.event_types, f"missing {required}"

    report = render_markdown(events)
    assert "| Unauthorised actions | 0 |" in report


def test_audit_report_flags_execution_without_policy_decision(tmp_path):
    from cicd_agent.memory.audit_report import load_events, summarise

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    rogue = {
        "timestamp": "2026-11-28T10:00:00",
        "event_type": "EXECUTION",
        "incident_id": "INC-rogue",
        "execution": {"action_id": "argocd_rollback", "success": True, "dry_run": False},
    }
    (audit_dir / "audit_20261128.jsonl").write_text(json.dumps(rogue) + "\n")

    summary = summarise(load_events(audit_dir))
    assert summary.unauthorised_executions == ["INC-rogue:argocd_rollback"]
    assert summary.policy_compliance_pct == 0.0


def test_audit_report_flags_human_action_without_approval(tmp_path):
    from cicd_agent.memory.audit_report import load_events, summarise

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    events = [
        {"timestamp": "2026-11-28T10:00:00", "event_type": "POLICY_DECISION", "incident_id": "INC-x",
         "policy_decision": {"allowed": True,
                             "action": {"id": "argocd_rollback", "approval_mode": "human"}}},
        {"timestamp": "2026-11-28T10:00:01", "event_type": "EXECUTION", "incident_id": "INC-x",
         "execution": {"action_id": "argocd_rollback", "success": True, "dry_run": False}},
    ]
    (audit_dir / "audit_20261128.jsonl").write_text("\n".join(json.dumps(e) for e in events) + "\n")

    summary = summarise(load_events(audit_dir))
    assert summary.unauthorised_executions == ["INC-x:argocd_rollback"]


# ═══════════════════════════════════════════════════════════════════════════════
# Approval channels
# ═══════════════════════════════════════════════════════════════════════════════


def test_approval_factory_defaults_to_cli(monkeypatch):
    from cicd_agent.approvals.cli_channel import CLIApprovalChannel
    from cicd_agent.approvals.factory import build_approval_channel
    from cicd_agent.config import settings

    monkeypatch.setattr(settings.agent, "approval_channel", "cli")
    assert isinstance(build_approval_channel(), CLIApprovalChannel)


def test_approval_factory_rejects_unknown_channel(monkeypatch):
    from cicd_agent.approvals.factory import build_approval_channel
    from cicd_agent.config import settings

    monkeypatch.setattr(settings.agent, "approval_channel", "carrier-pigeon")
    with pytest.raises(ValueError):
        build_approval_channel()


def test_teams_channel_requires_webhook(monkeypatch):
    from cicd_agent.approvals.teams_channel import TeamsApprovalChannel
    from cicd_agent.config import settings

    monkeypatch.setattr(settings.agent, "teams_webhook_url", None)
    with pytest.raises(RuntimeError):
        TeamsApprovalChannel()


@pytest.mark.asyncio
async def test_cli_channel_declines_when_not_interactive(monkeypatch, tmp_path):
    """Unattended runs default to 'no'."""
    import sys

    from cicd_agent.approvals.cli_channel import CLIApprovalChannel
    from cicd_agent.guardrails.runbook import RunbookLoader
    from cicd_agent.models import (ApprovalRequest, FailureEvent, FailureType,
                                   Investigation, SystemName)

    class _NoTTY:
        def isatty(self):
            return False

    monkeypatch.setattr(sys, "stdin", _NoTTY())

    (tmp_path / "runbook.yaml").write_text(RUNBOOK_YAML)
    action = RunbookLoader(tmp_path / "runbook.yaml").get("argocd_rollback")
    event = FailureEvent(system=SystemName.ARGOCD, failure_type=FailureType.BAD_DEPLOYMENT,
                         external_id="traffic-api", title="Degraded")
    inv = Investigation(failure_event=event, root_cause_summary="bad deploy", is_transient=False,
                        is_code_defect=False, reasoning="500s after deploy")

    response = await CLIApprovalChannel().request(
        ApprovalRequest(incident_id="INC-1", action=action, investigation=inv)
    )
    assert response.approved is False
