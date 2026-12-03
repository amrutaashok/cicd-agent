"""Core data models shared across all agent components."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


# ── Enumerations ──────────────────────────────────────────────────────────────


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ApprovalMode(str, Enum):
    AUTO = "auto"
    HUMAN = "human"


class IncidentStatus(str, Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    AWAITING_APPROVAL = "awaiting_approval"
    EXECUTING = "executing"
    RESOLVED = "resolved"
    ESCALATED = "escalated"
    SKIPPED = "skipped"  # already handled in a previous run


class FailureType(str, Enum):
    GITHUB_ACTIONS_FAILURE = "github_actions_failure"
    JENKINS_FAILURE = "jenkins_failure"
    BAD_DEPLOYMENT = "bad_deployment"
    ARGOCD_SYNC_FAILURE = "argocd_sync_failure"
    ARGOCD_OUT_OF_SYNC = "argocd_out_of_sync"
    AIRFLOW_TASK_FAILURE = "airflow_task_failure"
    CODE_DEFECT = "code_defect"
    UNKNOWN = "unknown"


class SystemName(str, Enum):
    GITHUB_ACTIONS = "github_actions"
    JENKINS = "jenkins"
    ARGOCD = "argocd"
    AIRFLOW = "airflow"
    TRAFFIC_API = "traffic_api"


# ── Failure detection models ──────────────────────────────────────────────────


class FailureEvent(BaseModel):
    """A raw failure signal detected from one of the CI/CD systems."""

    system: SystemName
    failure_type: FailureType
    external_id: str  # run ID, build number, task ID, etc.
    title: str
    details: dict[str, Any] = Field(default_factory=dict)
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    commit_sha: str | None = None
    commit_author: str | None = None


class Investigation(BaseModel):
    """Read-only investigation result produced by the AI model."""

    failure_event: FailureEvent
    root_cause_summary: str
    is_transient: bool
    is_code_defect: bool
    is_downstream_of: str | None = None  # external_id of the root cause incident
    proposed_action_id: str | None = None
    proposed_action_params: dict[str, Any] = Field(default_factory=dict)
    reasoning: str
    evidence: list[str] = Field(default_factory=list)  # log excerpts, commit details, etc.


# ── Policy and runbook models ─────────────────────────────────────────────────


class Precondition(BaseModel):
    type: str
    description: str
    # Additional fields are type-specific and stored freely
    model_config = {"extra": "allow"}


class RunbookAction(BaseModel):
    id: str
    description: str
    applies_to: list[str]
    risk_level: RiskLevel
    approval_mode: ApprovalMode
    max_attempts: int
    preconditions: list[Precondition] = Field(default_factory=list)
    parameters: dict[str, Any] = Field(default_factory=dict)
    # Steps run after the action has been validated, e.g. ["revert_issue"]
    follow_up: list[str] = Field(default_factory=list)
    # "remediate" runs the action on a system and validates it.
    # "escalate" hands the incident to a person: it opens an issue and ends the incident as escalated.
    kind: str = "remediate"


class PolicyDecision(BaseModel):
    allowed: bool
    action: RunbookAction | None = None
    denial_reason: str | None = None
    precondition_results: list[dict[str, Any]] = Field(default_factory=list)


# ── Approval models ───────────────────────────────────────────────────────────


class ApprovalRequest(BaseModel):
    incident_id: str
    action: RunbookAction
    investigation: Investigation
    requested_at: datetime = Field(default_factory=datetime.utcnow)


class ApprovalResponse(BaseModel):
    approved: bool
    approver: str | None = None
    reason: str | None = None
    responded_at: datetime = Field(default_factory=datetime.utcnow)


# ── Execution and validation models ──────────────────────────────────────────


class ExecutionResult(BaseModel):
    action_id: str
    success: bool
    output: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    executed_at: datetime = Field(default_factory=datetime.utcnow)
    dry_run: bool = True


class ValidationResult(BaseModel):
    validated: bool
    system: SystemName
    check_description: str
    actual_state: dict[str, Any] = Field(default_factory=dict)
    checked_at: datetime = Field(default_factory=datetime.utcnow)


# ── Incident (the full lifecycle record) ─────────────────────────────────────


class Incident(BaseModel):
    """Complete record of one failure from detection through resolution or escalation."""

    id: str
    failure_event: FailureEvent
    status: IncidentStatus = IncidentStatus.OPEN
    investigation: Investigation | None = None
    policy_decision: PolicyDecision | None = None
    approval: ApprovalResponse | None = None
    execution: ExecutionResult | None = None
    validation: ValidationResult | None = None
    escalation_issue_url: str | None = None
    follow_up_issue_url: str | None = None
    attempts: int = 0
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    notes: list[str] = Field(default_factory=list)


# ── Connectivity check ────────────────────────────────────────────────────────


class ConnectivityResult(BaseModel):
    system: SystemName
    reachable: bool
    latency_ms: float | None = None
    error: str | None = None
    checked_at: datetime = Field(default_factory=datetime.utcnow)
