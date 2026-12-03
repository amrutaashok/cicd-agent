"""Tests for failure memory and audit trail."""

import json

import pytest

from cicd_agent.memory.audit_trail import AuditTrail
from cicd_agent.memory.failure_memory import FailureMemory


@pytest.fixture
def memory(tmp_path):
    return FailureMemory(tmp_path / "memory.json")


@pytest.fixture
def audit(tmp_path):
    return AuditTrail(tmp_path / "audit")


# ── FailureMemory ─────────────────────────────────────────────────────────────


def test_new_incident_not_handled(memory):
    assert not memory.has_handled("INC-abc123")


def test_mark_handled_persists(memory, tmp_path):
    memory.mark_handled("INC-abc123", "resolved", "github_rerun_failed_jobs")
    # Reload from disk
    memory2 = FailureMemory(tmp_path / "memory.json")
    assert memory2.has_handled("INC-abc123")


def test_learn_and_recall(memory):
    sig = FailureMemory.make_signature("github_actions", "github_actions_failure", "ci")
    assert memory.recall(sig) is None  # nothing learned yet

    memory.learn(sig, "github_rerun_failed_jobs", notes="Flaky timing test")
    result = memory.recall(sig)

    assert result is not None
    assert result["action_id"] == "github_rerun_failed_jobs"
    assert result["success_count"] == 1


def test_learn_increments_success_count(memory):
    sig = FailureMemory.make_signature("jenkins", "jenkins_failure", "smoke-test")
    memory.learn(sig, "jenkins_rebuild")
    memory.learn(sig, "jenkins_rebuild")

    result = memory.recall(sig)
    assert result["success_count"] == 2


# ── AuditTrail ────────────────────────────────────────────────────────────────


def test_audit_writes_jsonl(audit, tmp_path):
    audit.record("TEST_EVENT", "INC-001", {"key": "value"})

    files = list((tmp_path / "audit").glob("*.jsonl"))
    assert len(files) == 1

    lines = files[0].read_text().strip().split("\n")
    assert len(lines) == 1

    entry = json.loads(lines[0])
    assert entry["event_type"] == "TEST_EVENT"
    assert entry["incident_id"] == "INC-001"
    assert entry["key"] == "value"


def test_audit_appends_multiple_entries(audit, tmp_path):
    audit.record("DETECTION", "INC-001", {})
    audit.record("INVESTIGATION", "INC-001", {})
    audit.record("EXECUTION", "INC-001", {})

    files = list((tmp_path / "audit").glob("*.jsonl"))
    lines = files[0].read_text().strip().split("\n")
    assert len(lines) == 3
