# Implementation Guide: Self-Healing CI/CD Operations Agent

**Document Version:** 1.0  
**Last Updated:** December 3, 2026

---

## Table of Contents

1. [Module Overview](#module-overview)
2. [Data Models](#data-models)
3. [Core Components](#core-components)
4. [Adapters](#adapters)
5. [Guard Logic](#guard-logic)
6. [Memory & Audit](#memory--audit)
7. [Testing Strategy](#testing-strategy)
8. [Extension Points](#extension-points)

---

## Module Overview

```
src/cicd_agent/
├── __init__.py                 # Package entry point
├── __main__.py                 # CLI runner
├── config.py                   # Configuration & environment
├── models.py                   # Data models (Pydantic)
│
├── agent/                      # Core orchestration
│   ├── orchestrator.py         # Main incident loop
│   ├── investigator.py         # AI-assisted RCA
│   ├── model_client.py         # LLM integration
│   └── validator.py            # Fix validation polling
│
├── adapters/                   # Platform integrations
│   ├── base.py                 # Abstract base class
│   ├── github_actions.py       # GitHub Actions adapter
│   ├── jenkins.py              # Jenkins adapter
│   ├── argocd.py               # Argo CD adapter
│   ├── airflow.py              # Apache Airflow adapter
│   ├── traffic_api.py          # Health probe service
│   └── mock.py                 # Mock systems (testing)
│
├── guardrails/                 # Policy & safety
│   ├── runbook.py              # Runbook loader
│   ├── policy_guard.py         # Action validator
│   ├── runbook_validator.py    # Runbook schema checker
│   └── preconditions.py        # Precondition checks
│
├── approvals/                  # Human-in-the-loop
│   ├── base.py                 # Abstract approval channel
│   ├── cli_channel.py          # Terminal prompts
│   ├── slack_channel.py        # Slack integration
│   ├── teams_channel.py        # Microsoft Teams
│   └── factory.py              # Channel factory
│
├── memory/                     # Incident tracking
│   ├── __init__.py             # Memory module
│   ├── failure_memory.py       # Dedup + learned fixes
│   └── audit_logger.py         # JSONL audit trail
│
├── utils/                      # Utilities
│   ├── id_generator.py         # Deterministic hashing
│   └── log_sanitiser.py        # Secret redaction
│
├── reporting/                  # Analysis & reporting
│   └── rca_report.py           # Root cause analysis
│
└── cli/                        # Command-line interface
    ├── main.py                 # Click CLI definition
    └── factory.py              # Adapter/channel factories
```

---

## Data Models

All data models are in `models.py` using Pydantic v2 for validation and serialization.

### Core Models

#### `FailureEvent`
Detected failure in a CI/CD system.

```python
class FailureEvent(BaseModel):
    system: SystemName  # GITHUB_ACTIONS, JENKINS, ARGOCD, AIRFLOW
    external_id: str  # Run ID, build number, etc.
    failure_type: FailureType  # Category: flaky_test, code_defect, etc.
    timestamp: datetime
    metadata: dict  # Logs, links, job names
```

#### `InvestigationData`
Information gathered for RCA.

```python
class InvestigationData(BaseModel):
    logs: str  # Sanitised, trimmed
    commits: list[Commit]  # Last few commits
    changed_files: list[str]  # Files modified
    history: dict  # Previous runs, state
    health_status: dict  # Service health at time of failure
```

#### `ProposalResult`
Model's proposal.

```python
class ProposalResult(BaseModel):
    action_id: str  # Must be in runbook
    parameters: dict  # Action-specific params
    reasoning: str  # Why this action
    confidence: float  # 0.0-1.0
```

#### `Incident`
Full incident with all state.

```python
class Incident(BaseModel):
    id: str  # hash(system:external_id)
    signature: str  # For memory lookup
    failure_event: FailureEvent
    investigation_data: InvestigationData | None
    proposal: ProposalResult | None
    approval_decision: ApprovalDecision | None
    execution_result: dict | None
    validation_result: dict | None
    final_outcome: IncidentOutcome  # resolved, escalated, skipped
    timestamp_created: datetime
    timestamp_completed: datetime | None
    audit_trail: list[AuditEvent]
```

#### `RunbookEntry`
An allowed action.

```python
class RunbookEntry(BaseModel):
    id: str  # Action ID
    description: str
    applies_to: list[FailureType]
    risk_level: RiskLevel  # low, medium, high
    approval_mode: ApprovalMode  # auto, human
    max_attempts: int
    preconditions: list[Precondition]
    follow_up: list[FollowUpAction]
```

---

## Core Components

### Orchestrator (`agent/orchestrator.py`)

The main incident loop. Runs one incident at a time.

```python
class Orchestrator:
    async def run(self):
        # Detect failures
        incidents = await self.detect_all_failures()
        
        # Sort: Argo CD → GitHub → Jenkins → Airflow
        incidents = self.sort_by_priority(incidents)
        
        for incident in incidents:
            # Skip if already handled
            if await self.memory.is_handled(incident.id):
                incident.final_outcome = IncidentOutcome.SKIPPED
                await self.audit_logger.log("incident_skipped", incident)
                continue
            
            # Investigate
            incident.investigation_data = await self.investigate(incident)
            
            # Propose
            incident.proposal = await self.investigator.propose(incident)
            
            # Guard
            guard_decision = await self.policy_guard.check(incident)
            if guard_decision.denied:
                incident.final_outcome = IncidentOutcome.ESCALATED
                await self.escalate(incident, guard_decision.reason)
                continue
            
            # Approve (if needed)
            if incident.proposal.risk_level == RiskLevel.MEDIUM:
                incident.approval_decision = await self.approval_channel.prompt(incident)
                if not incident.approval_decision.approved:
                    incident.final_outcome = IncidentOutcome.ESCALATED
                    await self.escalate(incident, "Approval declined")
                    continue
            
            # Execute
            incident.execution_result = await self.execute(incident)
            
            # Validate
            incident.validation_result = await self.validator.poll(incident)
            if incident.validation_result.fixed:
                incident.final_outcome = IncidentOutcome.RESOLVED
                await self.memory.record_resolved(incident)
                await self.run_follow_up(incident)
            else:
                incident.final_outcome = IncidentOutcome.ESCALATED
                await self.escalate(incident, "Validation failed")
            
            # Audit
            await self.audit_logger.log("incident_completed", incident)
```

### Investigator (`agent/investigator.py`)

AI-assisted RCA. Uses Claude, GPT-4, or a stub for testing.

```python
class Investigator:
    async def propose(self, incident: Incident) -> ProposalResult:
        # Fetch investigation data (read-only)
        incident.investigation_data = await self.adapter.fetch_investigation_data(
            incident.failure_event
        )
        
        # Recall hint from memory
        hint = await self.memory.recall_fix_hint(incident.signature)
        
        # Redact secrets
        sanitised_logs = self.log_sanitiser.redact(
            incident.investigation_data.logs
        )
        
        # Call model
        response = await self.model_client.propose_action(
            failure_type=incident.failure_type,
            logs=sanitised_logs,
            commits=incident.investigation_data.commits,
            hint=hint,
        )
        
        # Rewrite off-list actions to escalation
        if response.action_id not in self.runbook.action_ids():
            response.action_id = "escalate_to_commit_author"
        
        return response
```

### Policy Guard (`guardrails/policy_guard.py`)

Deterministic action validator. Checks:
1. Action in runbook
2. Applies to failure type
3. Attempt limit not exceeded
4. All preconditions pass

```python
class PolicyGuard:
    async def check(self, incident: Incident) -> GuardDecision:
        proposal = incident.proposal
        
        # Check 1: Action exists
        entry = self.runbook.get(proposal.action_id)
        if not entry:
            return GuardDecision(
                denied=True,
                reason=f"Unknown action: {proposal.action_id}"
            )
        
        # Check 2: Applies to this failure type
        if incident.failure_event.failure_type not in entry.applies_to:
            return GuardDecision(
                denied=True,
                reason=f"Action does not apply to {incident.failure_event.failure_type}"
            )
        
        # Check 3: Attempt limit
        attempts = await self.memory.count_attempts(incident.signature)
        if attempts >= entry.max_attempts:
            return GuardDecision(
                denied=True,
                reason=f"Attempt limit exceeded ({attempts} >= {entry.max_attempts})"
            )
        
        # Check 4: Preconditions
        for precond in entry.preconditions:
            result = await self.check_precondition(precond, incident)
            if not result.passed:
                return GuardDecision(
                    denied=True,
                    reason=f"Precondition failed: {result.reason}"
                )
        
        return GuardDecision(denied=False)
```

### Validator (`agent/validator.py`)

Polls the system until fixed or timeout.

```python
class Validator:
    async def poll(self, incident: Incident) -> dict:
        start = time.time()
        attempt = 0
        
        while time.time() - start < self.timeout_seconds:
            attempt += 1
            
            # Call adapter's validate_fix
            result = await self.adapter.validate_fix(incident.failure_event)
            
            if result["fixed"]:
                return {"fixed": True, "attempts": attempt, "time_seconds": time.time() - start}
            
            # Exponential backoff: 1s, 2s, 4s, 8s, capped at 30s
            wait = min(2 ** attempt, 30)
            await asyncio.sleep(wait)
        
        return {
            "fixed": False,
            "attempts": attempt,
            "reason": "Validation timeout"
        }
```

---

## Adapters

Each adapter implements the `BaseAdapter` interface.

### BaseAdapter (`adapters/base.py`)

```python
class BaseAdapter(ABC):
    system: SystemName
    
    @abstractmethod
    async def detect_failures(self) -> list[FailureEvent]:
        """Return all current failures in this system."""
    
    @abstractmethod
    async def fetch_investigation_data(self, event: FailureEvent) -> InvestigationData:
        """Fetch logs, commits, state for RCA."""
    
    @abstractmethod
    async def execute_action(self, action_id: str, params: dict, dry_run=True) -> dict:
        """Execute the action (or simulate in dry-run mode)."""
    
    @abstractmethod
    async def validate_fix(self, event: FailureEvent) -> dict:
        """Poll until fixed or timeout."""
```

### GitHub Actions Adapter (`adapters/github_actions.py`)

Implements detection of flaky tests and code defects.

**Detect:**
- Query: `GET /repos/{owner}/{repo}/actions/runs?status=failure`
- Categorise by commit changes: doc-only → flaky test, code changed → code defect

**Fetch Investigation Data:**
- Job logs: `GET /repos/{owner}/{repo}/actions/runs/{run_id}/jobs`
- Last commit: `GET /repos/{owner}/{repo}/commits/{ref}`
- Changed files: `GET /repos/{owner}/{repo}/commits/{ref}`

**Execute Action:**
- `github_rerun`: `POST /repos/{owner}/{repo}/actions/runs/{run_id}/rerun`

**Validate Fix:**
- Poll: `GET /repos/{owner}/{repo}/actions/runs/{run_id}`
- Check: `conclusion != null and conclusion == "success"`

### Jenkins Adapter (`adapters/jenkins.py`)

**Detect:**
- Query: `GET /api/json?tree=jobs[name,lastBuild[status]]`
- Filter for failed builds

**Fetch:**
- Logs: `GET /job/{job}/lastFailedBuild/consoleText`
- SCM: `GET /job/{job}/lastBuild/api/json?tree=changeSets[*]`

**Execute:**
- `jenkins_rebuild`: `POST /job/{job}/buildWithParameters`

**Validate:**
- Poll: `GET /job/{job}/lastBuild/api/json`
- Check: `result == "SUCCESS"`

### Argo CD Adapter (`adapters/argocd.py`)

**Detect:**
- Query: `GET /api/v1/applications`
- Filter for `status.operationState.phase == Failed`

**Fetch:**
- App state: `GET /api/v1/applications/{name}`
- Logs: `GET /api/v1/applications/{name}/logs?logSelector=...`

**Execute:**
- `argocd_rollback`: `PUT /api/v1/applications/{name}/sync` with `revision: <previous>`

**Validate:**
- Poll: `GET /api/v1/applications/{name}`
- Check: `status.operationState.phase == Succeeded`

### Airflow Adapter (`adapters/airflow.py`)

**Detect:**
- Query: `GET /api/v1/dags/{dag_id}/dagRuns`
- Filter for state=`failed`

**Fetch:**
- Task logs: `GET /api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}/logs`

**Execute:**
- `airflow_clear_task`: `POST /api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}/clear`

**Validate:**
- Poll: `GET /api/v1/dags/{dag_id}/dagRuns`
- Check: Latest run state is not failed

### Mock Adapter (`adapters/mock.py`)

For testing without infrastructure. Reads injected failures from files and uses shared `MockWorld`.

```python
class MockAdapter(BaseAdapter):
    def __init__(self, scenario_name: str):
        self.state_file = f".scenario_state/{scenario_name}.json"
        self.world = MockWorld()  # Shared state across adapters
    
    async def detect_failures(self):
        # Read from .scenario_state/<scenario>.json
        state = json.load(open(self.state_file))
        return [FailureEvent(**event) for event in state.get("failures", [])]
    
    async def execute_action(self, action_id, params, dry_run=True):
        # Update MockWorld to simulate effect
        # E.g., argocd_rollback: set deployment.rolled_back = True
        # Then health probe sees healthy = True in next call
        self.world.apply_action(action_id, params)
        return {"success": True, "dry_run": dry_run}
```

---

## Guard Logic

### Preconditions

Deterministic checks against live systems (or mock state).

```python
class PreconditionChecker:
    async def check_service_health(self, precond: Precondition, incident: Incident) -> dict:
        """Check if a service is healthy."""
        if precond.target == "traffic_api":
            async with httpx.AsyncClient() as client:
                try:
                    resp = await client.get(f"{self.traffic_api_url}/health")
                    return {
                        "passed": resp.status_code == 200,
                        "reason": "Service healthy" if resp.status_code == 200 else "Service unhealthy"
                    }
                except Exception as e:
                    return {"passed": False, "reason": f"Cannot reach service: {e}"}
    
    async def check_deployment_state(self, precond: Precondition, incident: Incident) -> dict:
        """Check deployment state."""
        if precond.target == "argocd":
            # Fetch from Argo CD
            app = await self.argocd_adapter.get_application(...)
            state = app.status.operationState.phase
            allowed = set(precond.allowed_states)
            return {
                "passed": state in allowed,
                "reason": f"Deployment state: {state}"
            }
    
    async def check_files_changed(self, precond: Precondition, incident: Incident) -> dict:
        """Check if commit touched specified files."""
        # Files changed are in investigation_data
        changed_files = set(incident.investigation_data.changed_files)
        required_patterns = set(precond.paths)
        
        matches = any(
            any(re.match(pattern, f) for f in changed_files)
            for pattern in required_patterns
        )
        
        return {
            "passed": matches,
            "reason": f"Changed files: {', '.join(changed_files)}"
        }
```

---

## Memory & Audit

### Memory (`memory/failure_memory.py`)

Stores handled incidents and learned fixes.

```python
class FailureMemory:
    def __init__(self, file_path: str):
        self.file_path = file_path
        self.data = self.load()
    
    async def is_handled(self, incident_id: str) -> bool:
        """Check if this exact incident was already handled."""
        return incident_id in self.data.get("incidents_handled", {})
    
    async def record_resolved(self, incident: Incident):
        """Store a resolved incident and learned fix."""
        # Store incident
        self.data["incidents_handled"][incident.id] = {
            "signature": incident.signature,
            "action": incident.proposal.action_id,
            "outcome": "resolved",
            "timestamp": incident.timestamp_completed.isoformat()
        }
        
        # Store learned fix
        sig = incident.signature
        if sig not in self.data.get("learned_fixes", {}):
            self.data["learned_fixes"][sig] = {
                "action_id": incident.proposal.action_id,
                "success_count": 1,
                "last_used": incident.timestamp_completed.isoformat()
            }
        else:
            self.data["learned_fixes"][sig]["success_count"] += 1
            self.data["learned_fixes"][sig]["last_used"] = incident.timestamp_completed.isoformat()
        
        self.save()
    
    async def recall_fix_hint(self, signature: str) -> str | None:
        """Get the last successful fix for this signature."""
        learned = self.data.get("learned_fixes", {}).get(signature)
        if learned:
            return f"Previous success: {learned['action_id']} ({learned['success_count']} times)"
        return None
```

### Audit Logger (`memory/audit_logger.py`)

Append-only JSONL for compliance.

```python
class AuditLogger:
    def __init__(self, audit_dir: str):
        self.audit_dir = audit_dir
        self.file = self.open_audit_file()
    
    async def log(self, event_type: str, incident: Incident):
        """Append an event to the audit trail."""
        event = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "incident_id": incident.id,
            "failure_type": incident.failure_event.failure_type.value,
            "action_id": incident.proposal.action_id if incident.proposal else None,
            "outcome": incident.final_outcome.value if incident.final_outcome else None,
        }
        
        self.file.write(json.dumps(event) + "\n")
        self.file.flush()
```

---

## Testing Strategy

### Test Organization

```
tests/
├── test_guard_denials.py       # Precondition failures
├── test_policy_guard.py        # Allow-list logic
├── test_escalation.py          # Escalation rules
├── test_scenarios.py           # End-to-end scenarios
├── test_execution.py           # Execute & validate
├── test_memory.py              # Dedup & learned fixes
└── test_log_sanitiser.py       # Secret redaction
```

### Test Example: Guard Denial

```python
async def test_guard_denies_unhealthy_service():
    """Jenkins rebuild should be denied if service is unhealthy."""
    incident = Incident(
        failure_event=FailureEvent(
            system=SystemName.JENKINS,
            failure_type=FailureType.JENKINS_BUILD_FAILED,
            ...
        ),
        proposal=ProposalResult(action_id="jenkins_rebuild", ...)
    )
    
    # Service is unhealthy
    mock_traffic_api.set_health(False)
    
    # Guard should deny
    decision = await guard.check(incident)
    assert decision.denied is True
    assert "service_health" in decision.reason
```

### Test Example: Scenario (Flaky Test)

```python
async def test_scenario_flaky_test():
    """Flaky test should be re-run and pass."""
    orchestrator = Orchestrator(adapters=[mock_adapter], ...)
    
    # Inject flaky test failure
    mock_adapter.inject_failure(FailureEvent(
        system=SystemName.GITHUB_ACTIONS,
        failure_type=FailureType.GITHUB_FLAKY_TEST,
        ...
    ))
    
    # Run agent
    result = await orchestrator.run()
    
    # Expect resolution
    assert result.incidents[0].final_outcome == IncidentOutcome.RESOLVED
    assert result.incidents[0].proposal.action_id == "github_rerun"
```

---

## Extension Points

### Adding a New System

Follow the GitLab CI example from the design document:

1. **Create adapter:** `src/cicd_agent/adapters/gitlab_ci.py`
2. **Add models:** Update `SystemName` and `FailureType` enums in `models.py`
3. **Register adapter:** Add to `cli/factory.py`
4. **Update runbook:** Add entries for GitLab actions
5. **Add tests:** `tests/test_gitlab_adapter.py`

### Adding a New Precondition Type

1. **Add to enum:** `PreconditionType` in `models.py`
2. **Implement checker:** Add method to `PreconditionChecker`
3. **Update guard:** Add branch in `policy_guard.py`
4. **Document:** Update runbook schema docs

### Adding a New Approval Channel

1. **Create subclass:** `approvals/acme_channel.py` → `BaseApprovalChannel`
2. **Implement:** `async def prompt()` method
3. **Register:** Add to `approvals/factory.py`
4. **Config:** Add env vars to `.env.example`

---

## Configuration

Configuration is loaded from `.env` and environment variables.

```python
class Config:
    # Model provider
    MODEL_PROVIDER: str  # anthropic, openai, azure
    MODEL_NAME: str
    ANTHROPIC_API_KEY: str = None
    OPENAI_API_KEY: str = None
    
    # GitHub
    GITHUB_TOKEN: str
    GITHUB_OWNER: str
    GITHUB_REPO: str
    
    # Jenkins
    JENKINS_URL: str
    JENKINS_USER: str
    JENKINS_TOKEN: str
    
    # Argo CD
    ARGOCD_URL: str
    ARGOCD_TOKEN: str
    ARGOCD_VERIFY_SSL: bool = True
    
    # Airflow
    AIRFLOW_URL: str
    AIRFLOW_USER: str
    AIRFLOW_PASSWORD: str
    
    # Traffic API (health probe)
    TRAFFIC_API_URL: str
    TRAFFIC_API_HEALTH_PATH: str
    TRAFFIC_API_ERROR_RATE_THRESHOLD: float
    
    # Agent
    AGENT_EXECUTE: bool = False
    AGENT_LOG_MAX_BYTES: int = 8192
    AGENT_APPROVAL_TIMEOUT_SECONDS: int = 300
    
    # Approvals
    APPROVAL_CHANNEL: str  # cli, slack, teams
    SLACK_BOT_TOKEN: str = None
    TEAMS_WEBHOOK_URL: str = None
    
    # Memory & audit
    AUDIT_DIR: str = "audit"
    MEMORY_FILE: str = "memory/failure_memory.json"
```

---

## Running Tests

```bash
# Install dev dependencies
pip install -e ".[dev]"

# Run all tests
pytest tests -v

# Run specific test file
pytest tests/test_policy_guard.py -v

# Run with coverage
pytest tests --cov=src/cicd_agent

# Run with log output
pytest tests -v -s
```

---

## Debugging

### Enable verbose logging

```bash
export CICD_AGENT_DEBUG=true
python -m cicd_agent run
```

### Inspect memory

```bash
python -m cicd_agent memory-inspect --memory-file memory/failure_memory.json
```

### Inspect audit trail

```bash
tail -f audit/audit_$(date +%Y%m%d).jsonl
```

### Guard report (dry-run)

```bash
python -m cicd_agent guard-report --mock
```

---

## Performance Considerations

- **One incident at a time**: No parallelism; each run is deterministic
- **Polling validation**: Linear backoff (1s, 2s, 4s, 8s, capped 30s)
- **Model calls**: Synchronous via thread pool; one call per incident
- **HTTP clients**: Async httpx for adapter calls
- **Memory**: In-process JSON; suitable for 1000s of incidents/day

---

## Security

- **Secrets redaction**: Log sanitiser redacts tokens, keys, credentials
- **Fail-closed preconditions**: Any error = action denied
- **Allow-list policy**: Only runbook actions allowed
- **No auto-revert**: Commits never automatically reverted
- **Data protection**: Logs trimmed before model; audit trail immutable

---

## Troubleshooting

### "Unknown action" error
- Check action is in `runbook.yaml`
- Verify `action_id` spelling (case-sensitive)
- Ensure action applies to this failure type (`applies_to` list)

### Precondition always fails
- Check precondition type is implemented in `PreconditionChecker`
- Verify target system is reachable (use `check-connectivity` command)
- Review precondition configuration in runbook

### Model does not propose expected action
- Check investigator is using real model (not stub) with `--model anthropic`
- Review model prompt in `investigator.py`
- Inspect logs (redacted) sent to model

### Approval timeout
- Increase `AGENT_APPROVAL_TIMEOUT_SECONDS` in `.env`
- Verify approval channel is configured correctly
- Check approver is monitoring the channel (CLI, Slack, Teams)

