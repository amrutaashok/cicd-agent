# Architecture Deep Dive: Self-Healing CI/CD Operations Agent

**Document Version:** 1.0  
**Last Updated:** December 3, 2026

---

## Overview

This document provides a deep architectural analysis of the Self-Healing CI/CD Operations Agent, including data flow, decision points, failure modes, and scalability considerations.

---

## 1. System Architecture Diagram

```
┌──────────────────────────────────────────────────────────────────────┐
│                         ORCHESTRATOR                                  │
│  (agent/orchestrator.py)                                              │
│  Responsible for: incident loop, ordering, state machine             │
└───────┬────────────────────────────────────────────────────┬──────────┘
        │                                                    │
        ▼                                                    ▼
┌─────────────────────┐                            ┌──────────────────┐
│  DETECT FAILURES    │                            │   SORTED QUEUE   │
│                     │                            │                  │
│ • GitHub Actions    │◄──────────────────────────►│ 1. Argo CD       │
│ • Jenkins           │      (via adapters)        │ 2. GitHub        │
│ • Argo CD           │                            │ 3. Jenkins       │
│ • Airflow           │                            │ 4. Airflow       │
│ • Traffic API       │                            │                  │
└─────────────────────┘                            └──────────────────┘
        │                                                    │
        └────────────────────┬─────────────────────────────┘
                             ▼
                    ┌────────────────────┐
                    │  PER-INCIDENT LOOP │
                    │                    │
                    │ For each incident: │
                    └────┬───────────────┘
                         │
        ┌────────────────┴────────────────┐
        │                                 │
        ▼                                 ▼
   ┌─────────────┐          ┌────────────────────────┐
   │   SKIP?     │          │  INVESTIGATE (RO)      │
   │             │          │                        │
   │ In memory?  │──No──►   │ Fetch logs, commits,   │
   │             │          │ state, health, changed │
   │ Yes─►Skip   │          │ files; redact secrets  │
   └─────────────┘          │ trim logs             │
                            └───────┬────────────────┘
                                    │
                                    ▼
                            ┌────────────────────┐
                            │   INVESTIGATE (AI) │
                            │                    │
                            │ Recall hint;       │
                            │ call model;        │
                            │ rewrite off-list   │
                            │ proposals          │
                            └────────┬───────────┘
                                     │
                                     ▼
                            ┌──────────────────────┐
                            │  POLICY GUARD        │
                            │                      │
                            │ Check 1: Runbook?   │
                            │ Check 2: Applies?   │
                            │ Check 3: Attempts?  │
                            │ Check 4: Precond?   │
                            └──┬────────────────┬──┘
                               │                │
                        Denied◄─┴─►Allowed     │
                               │                │
                        Escalate              Continue
                               │                │
                               │                ▼
                               │        ┌──────────────────┐
                               │        │  APPROVE?        │
                               │        │                  │
                               │        │ Risk = low?      │
                               │        │   → auto-approve │
                               │        │                  │
                               │        │ Risk = medium?   │
                               │        │   → ask human    │
                               │        │                  │
                               │        │ Risk = high?     │
                               │        │   → escalate     │
                               │        └──┬────────┬───┬──┘
                               │           │        │   │
                               │        Yes │ Timeout │ No
                               │           │        │   │
                               │        Continue  Escalate
                               │           │        │   │
                               ▼           ▼        ▼   ▼
                        ┌────────────────────────────────────────┐
                        │  EXECUTE (or dry-run)                  │
                        │                                        │
                        │  Call adapter.execute_action()         │
                        │  (creates issue, triggers job, rolls   │
                        │  back deployment, clears task)         │
                        └────────┬─────────────────────────────┬──┘
                                 │                             │
                        Success ─┤                      ◄──── Failure
                                 │                             │
                                 ▼                             ▼
                        ┌────────────────────┐      ┌──────────────────┐
                        │  VALIDATE (poll)   │      │   ESCALATE       │
                        │                    │      │                  │
                        │  While not timeout:│      │  Open issue;     │
                        │   • Backoff poll   │      │  notify owner    │
                        │   • Check health   │      │                  │
                        │   • If green→✓     │      │  Outcome:        │
                        │                    │      │  ESCALATED       │
                        └────┬────────────┬──┘      └──────────────────┘
                             │            │
                      Success │            └─ Timeout
                             │                    │
                             ▼                    ▼
                    ┌──────────────────┐  ┌──────────────────┐
                    │  LEARN & FOLLOW  │  │  ESCALATE        │
                    │                  │  │                  │
                    │ Record fix;      │  │  Outcome:        │
                    │ increment count  │  │  ESCALATED       │
                    │                  │  │                  │
                    │ Run follow-ups:  │  └──────────────────┘
                    │ • Open issues    │
                    │ • Post messages  │
                    │                  │
                    │ Outcome:         │
                    │ RESOLVED         │
                    └──────────────────┘
                             │
                             ▼
                    ┌──────────────────┐
                    │  AUDIT LOG       │
                    │  Record outcome  │
                    │  to JSONL        │
                    └──────────────────┘
```

---

## 2. Data Flow

### Stage 1: Detection

**Input:** Current state of CI/CD systems (GitHub Actions, Jenkins, Argo CD, Airflow, Traffic API)

**Process:**
```
For each adapter in [github_actions, jenkins, argocd, airflow]:
  failures = adapter.detect_failures()  # Query REST API or mock
  for failure in failures:
    incident_id = hash(system:external_id)
    signature = f"{system}:{failure_type}:{job_name}"
    yield FailureEvent(id, signature, type, metadata)
```

**Output:** List of `FailureEvent` objects, unsorted

**Key Points:**
- Each system returns failures independently
- Failures are categorised by type (flaky_test, code_defect, etc.)
- No filtering; all failures returned

### Stage 2: Sorting & Deduplication

**Input:** List of `FailureEvent` objects

**Process:**
```
# Sort by priority (Argo CD → GitHub → Jenkins → Airflow)
# This ensures root causes are handled first
incidents = sort_by_priority(failures)

# Dedup: Check if each incident_id is in memory
# If yes, mark as SKIPPED; skip to next
for incident in incidents:
  if memory.is_handled(incident.id):
    incident.final_outcome = SKIPPED
  else:
    queue.append(incident)
```

**Output:** Sorted queue of unique incidents to process

**Key Points:**
- Ordering is deterministic (not AI-learned)
- Prevents duplicate work; already-fixed incidents not re-fixed
- Skipped incidents are recorded in audit trail

### Stage 3: Investigation

**Input:** Single `FailureEvent` for one incident

**Process:**
```
# Fetch investigation data (read-only)
investigation_data = await adapter.fetch_investigation_data(failure_event)
# Includes: logs, commits, changed files, health metrics

# Redact secrets from logs
sanitised_logs = log_sanitiser.redact(investigation_data.logs)

# Trim logs to max bytes (default 8KB)
# Keep the tail (error message is usually at the end)
trimmed_logs = sanitised_logs[-AGENT_LOG_MAX_BYTES:]

# Recall hint from memory
hint = memory.recall_fix_hint(incident.signature)
# Example: "Previous success: github_rerun (3 times)"

# Prepare context for model
context = {
  "failure_type": incident.failure_type,
  "logs": trimmed_logs,
  "commits": investigation_data.commits,
  "changed_files": investigation_data.changed_files,
  "hint": hint,
}
```

**Output:** Investigation data object with sanitised, trimmed context

**Key Points:**
- Read-only; no systems modified
- Secrets redacted before model sees them
- Hint is passed but not forced (model can ignore)
- Logs trimmed to prevent injection attacks and reduce model cost

### Stage 4: Proposal

**Input:** Investigation context

**Process:**
```
# Call model (or stub for testing)
response = await model_client.propose(context)

# Rewrite off-list actions to escalation
if response.action_id not in runbook.action_ids():
  response.action_id = "escalate_to_commit_author"

# Return proposal
return ProposalResult(
  action_id=response.action_id,
  parameters=response.parameters,
  reasoning=response.reasoning,
)
```

**Output:** `ProposalResult` with single action ID, parameters, reasoning

**Key Points:**
- One action per incident; no chains
- Off-list actions rewritten to escalation (second layer of defence)
- Parameters are not validated here (guard does that)

### Stage 5: Policy Guard

**Input:** Incident with proposal

**Process:**
```
# Check 1: Is the action defined in the runbook?
entry = runbook.get(proposal.action_id)
if not entry:
  return DENY("Unknown action")

# Check 2: Does this action apply to this failure type?
if incident.failure_type not in entry.applies_to:
  return DENY("Does not apply to this failure type")

# Check 3: Have we exceeded the attempt limit?
attempts = memory.count_attempts(incident.signature)
if attempts >= entry.max_attempts:
  return DENY("Attempt limit exceeded")

# Check 4: Do all preconditions pass?
for precond in entry.preconditions:
  result = await check_live_precondition(precond, incident)
  if not result.passed:
    return DENY(result.reason)

return ALLOW()
```

**Output:** `GuardDecision` with `allowed=True/False` and reason

**Key Points:**
- All checks are deterministic (no model involved)
- Preconditions checked against live systems (not model output)
- If any check fails → entire action is denied
- Unknown preconditions fail closed

### Stage 6: Approval (if Medium-Risk)

**Input:** Incident with allowed action

**Process:**
```
# Determine risk level
risk = runbook.get(action_id).risk_level

if risk == LOW:
  approval = auto_approve()
elif risk == MEDIUM:
  approval = await approval_channel.prompt(incident)
  # Wait for human decision (timeout = decline)
elif risk == HIGH:
  escalate_immediately()
  return

if not approval.approved:
  escalate(reason="Approval declined")
  return
```

**Output:** `ApprovalDecision` with `approved=True/False`

**Key Points:**
- Low-risk actions never prompt
- Medium-risk actions require human approval
- High-risk actions escalate immediately
- Timeout is treated as "no"

### Stage 7: Execution

**Input:** Approved incident

**Process:**
```
# Prepare parameters
params = {
  key: proposal.parameters[key]
  for key in runbook.get(action_id).parameters
}

# Execute (or dry-run)
if dry_run_mode:
  result = adapter.execute_action(action_id, params, dry_run=True)
  # Logs "[DRY RUN] Would ..." but changes nothing
else:
  result = adapter.execute_action(action_id, params, dry_run=False)
  # Actually calls API: GitHub, Jenkins, Argo CD, Airflow
```

**Output:** Execution result with status, message, ID of action taken

**Key Points:**
- Same code path for dry-run and execute (switch is `dry_run` flag)
- Dry-run does not modify memory or open issues
- Result includes reference IDs for tracking

### Stage 8: Validation

**Input:** Executed action

**Process:**
```
# Poll until fixed or timeout
start_time = time.time()
attempt = 0

while time.time() - start_time < VALIDATION_TIMEOUT:
  attempt += 1
  
  # Call adapter to check current state
  result = await adapter.validate_fix(failure_event)
  
  if result["fixed"]:
    return {"fixed": True, "attempts": attempt, "time": time.time() - start_time}
  
  # Exponential backoff: 1s, 2s, 4s, 8s, capped at 30s
  wait = min(2 ** attempt, 30)
  await asyncio.sleep(wait)

# Timeout
return {"fixed": False, "reason": "Validation timeout"}
```

**Output:** Validation result with `fixed=True/False`

**Key Points:**
- Polling works the same for all systems
- Exponential backoff avoids overwhelming systems
- Only confirmed fixes count as success
- Timeout = escalation

### Stage 9: Learning or Escalation

**Input:** Validation result

**Process:**
```
if validation_result.fixed:
  # Store learned fix
  memory.record_resolved(incident)
  # {signature: {action_id: X, success_count: N, last_used: T}}
  
  # Run follow-up actions
  entry = runbook.get(action_id)
  for follow_up in entry.follow_up:
    if follow_up.type == "revert_issue":
      # Open GitHub issue asking owner to revert the commit
      github_adapter.create_issue(...)
    elif follow_up.type == "notify":
      # Post Slack message, etc.
      post_notification(...)
  
  # Outcome
  incident.final_outcome = RESOLVED
else:
  # Validation failed or timeout
  escalate(incident, reason=validation_result.reason)
  incident.final_outcome = ESCALATED
```

**Output:** Incident with final outcome and learned fix (if resolved)

**Key Points:**
- Learned fix is a hint, not mandatory (guard still decides)
- Follow-up actions run after resolution
- Commits are never automatically reverted (only issue opened)
- Failure to validate = escalation

### Stage 10: Audit Logging

**Input:** Completed incident

**Process:**
```
# Append one line per event (JSONL format)
# One file per day: audit/audit_YYYYMMDD.jsonl

audit_logger.log({
  "timestamp": now.isoformat(),
  "event_type": "incident_completed",
  "incident_id": incident.id,
  "failure_type": incident.failure_type,
  "action_id": incident.proposal.action_id,
  "outcome": incident.final_outcome,
  "time_seconds": incident.duration,
})
```

**Output:** Immutable audit trail (append-only)

**Key Points:**
- Audit trail is immutable (append-only JSONL)
- All events recorded (skipped, escalated, resolved)
- Used for compliance reporting and debugging

---

## 3. Precondition Decision Tree

Preconditions are checked **live** against real systems (or mock state), never trusting model output.

```
Check: service_health
├─ Query: GET /health
├─ Requirement: HTTP 2xx within timeout
└─ Failure outcome: Action denied

Check: deployment_state
├─ Query: GET /api/applications/{name}
├─ Requirement: status in [progressing, failed]
└─ Failure outcome: Action denied

Check: pipeline_state
├─ Query: GET /api/pipelines/{id}
├─ Requirement: status in [failed, running]
└─ Failure outcome: Action denied

Check: files_changed
├─ Query: GET /repos/{owner}/{repo}/commits/{ref}
├─ Requirement: Changed files match patterns (regex)
└─ Failure outcome: Action denied

Check: upstream_resolved
├─ Query: memory.is_resolved({upstream_system})
├─ Requirement: Previous incident in upstream system resolved
└─ Failure outcome: Action denied (downstream fix deferred)

Check: run_attempt_limit
├─ Query: memory.count_attempts({signature})
├─ Requirement: attempts < max_attempts
└─ Failure outcome: Action denied

Unknown precondition type
├─ Query: N/A
├─ Requirement: Type must be in PreconditionType enum
└─ Failure outcome: **FAIL CLOSED** (action denied)

Network/API error
├─ Query: (failed)
├─ Requirement: N/A (precondition cannot be verified)
└─ Failure outcome: **FAIL CLOSED** (action denied)
```

---

## 4. Failure Modes & Recovery

### Mode 1: Service Unreachable

**Scenario:** GitHub API is down when fetching logs.

**Flow:**
```
adapter.fetch_investigation_data() → ConnectionError
│
└─ Exception caught → incident.investigation_data = None
│
└─ Guard precondition "github_api_reachable" fails
│
└─ Action denied → incident.final_outcome = ESCALATED
│
└─ Audit log records: "GitHub API unreachable"
```

**Recovery:** Manual investigation required; human opens issue on repo.

### Mode 2: Precondition Temporarily Fails

**Scenario:** Argo CD service is briefly unhealthy (transient blip).

**Flow:**
```
Check: service_health
│
└─ GET /health → 503 Service Unavailable
│
└─ Precondition fails → action denied
│
└─ incident.final_outcome = ESCALATED
│
└─ Audit log records: "Service health check failed"
│
└─ Manual retry: Run agent again once service recovers
```

**Recovery:** Automatic on next run (precondition re-checked live).

### Mode 3: Validation Timeout

**Scenario:** Health probe does not return green within timeout.

**Flow:**
```
Validator polls health endpoint
│
├─ Attempt 1 (1s):  500 Internal Server Error
├─ Attempt 2 (2s):  502 Bad Gateway
├─ Attempt 3 (4s):  503 Service Unavailable
├─ ...
└─ Attempt N:  TIMEOUT EXCEEDED
│
└─ Validation fails → incident.final_outcome = ESCALATED
│
└─ Audit log records: "Validation timeout after Ns"
```

**Recovery:** Manual investigation; check health endpoint logs.

### Mode 4: Model Proposes Unknown Action

**Scenario:** Model suggests `restart_job` but only `rerun_job` is in runbook.

**Flow:**
```
Investigator.propose() → "restart_job"
│
└─ Guard Check 1: "restart_job" in runbook? NO
│
└─ Rewrite to escalation: action_id = "escalate_to_commit_author"
│
└─ Continue with escalation action (instead of proposed action)
│
└─ Audit log records: "Proposal rewritten to escalation"
```

**Recovery:** Automatic (escalation is second layer of defence).

### Mode 5: Off-List Precondition in Runbook

**Scenario:** Runbook has `type: check_docker_registry` but code doesn't implement it.

**Flow:**
```
Guard.check() → encounters unknown precondition type
│
└─ Exception caught → **FAIL CLOSED**
│
└─ Action denied → incident.final_outcome = ESCALATED
│
└─ Audit log records: "Unknown precondition type"
│
└─ Validation fails during runbook load: `validate-runbook` command
```

**Recovery:** Fix runbook to use known precondition type.

### Mode 6: Approval Timeout

**Scenario:** Human does not respond to approval prompt within 5 minutes.

**Flow:**
```
approval_channel.prompt(incident)
│
└─ Wait for human input or timeout
│
├─ If input received: approval_decision = input
├─ If timeout: approval_decision = DECLINE
│
└─ If declined: incident.final_outcome = ESCALATED
│
└─ Audit log records: "Approval timeout"
```

**Recovery:** Manual override; run again with `--execute` or adjust timeout.

### Mode 7: Duplicate Incident (Already Handled)

**Scenario:** Same failure detected twice (or agent runs twice).

**Flow:**
```
Detect: incident_id = hash(system:external_id)
│
└─ Check memory: is_handled(incident_id)? YES
│
└─ incident.final_outcome = SKIPPED
│
└─ Audit log records: "Incident skipped (already handled)"
│
└─ No work done; no changes made
```

**Recovery:** Automatic (deduplication is built-in).

---

## 5. Cascading Failures & Recovery

### Example: Bad Deployment Cascade

**Timeline:**

```
T1: Argo CD deployment fails (new service image broken)
    └─ Incident A detected
    
T2: GitHub Actions workflow fails (waiting for deployment)
    └─ Incident B detected (but downstream of A)
    
T3: Jenkins build fails (health check failing)
    └─ Incident C detected (but downstream of A)
    
T4: Airflow task fails (service health check)
    └─ Incident D detected (but downstream of A)
```

**Agent's Handling (Root-Cause-First):**

```
Incident A (Argo CD)
├─ Propose: argocd_rollback
├─ Guard: Checks preconditions
│  ├─ service_health → false (service unhealthy after deploy)
│  └─ deployment_state → "failed" (OK)
├─ Guard decision: DENY (service health check fails)
│
├─ [Alternative path if rollback allowed]
├─ Approve: Human says YES
├─ Execute: Rollback to previous revision
├─ Validate: Poll health → GREEN (previous revision works)
├─ Outcome: RESOLVED
├─ Follow-up: Open issue to revert commit
└─ Record in memory: Rollback successful
    
    ▼ SERVICE NOW HEALTHY ▼
    
Incident C (Jenkins)
├─ Propose: jenkins_rebuild
├─ Guard: Checks preconditions
│  ├─ service_health → true (NOW HEALTHY)
│  └─ pipeline_state → "failed" (OK)
├─ Guard decision: ALLOW (preconditions pass)
├─ Approve: Auto (low risk)
├─ Execute: Trigger rebuild
├─ Validate: Poll build status → SUCCESS
├─ Outcome: RESOLVED
└─ Record in memory

Incident D (Airflow)
├─ Propose: airflow_clear_task
├─ Guard: Checks preconditions
│  ├─ service_health → true (HEALTHY)
│  └─ task_state → "failed" (OK)
├─ Guard decision: ALLOW (preconditions pass)
├─ Approve: Auto (low risk)
├─ Execute: Clear task (retry in next DAG run)
├─ Validate: Poll DAG → next run succeeds
├─ Outcome: RESOLVED
└─ Record in memory

Incident B (GitHub Actions)
└─ Already resolved by upstream (Argo CD rollback)
   because deployment is now healthy
   (may skip or auto-resolve if re-detected)
```

**Key Points:**
- Root cause (Argo CD) is handled first (ordering)
- Downstream incidents are denied until upstream is fixed (preconditions)
- Once upstream is resolved, downstream incidents are allowed
- All incidents are logged in audit trail with reasons

---

## 6. Scaling Considerations

### Horizontal Scaling

**Current Design (One Incident at a Time):**
- Deterministic, fully auditable
- No parallelism; suitable for 100-1000 incidents/day
- Easy to reason about; no race conditions

**Future Extension (If Needed):**
```
If incidents > 1000/day:
├─ Parallel orchestrators (one per system?)
├─ Distributed memory (Redis or DynamoDB)
├─ Shared audit trail (central log store)
└─ Coordination to avoid duplicate work
```

### Validation Polling

**Current Design:**
- Synchronous polling with exponential backoff
- Keeps run open during validation
- Suitable for < 1 hour typical validation time

**Optimization:**
- Could defer validation to separate job
- Or use event-driven webhooks (more complex)

### Model Calls

**Current Design:**
- One synchronous call per incident
- Runs in thread pool (no async bloat)
- Suitable for 1-10s RCA time per incident

**Optimization:**
- Batch similar incidents for cost savings
- Or use cheaper model for pre-screening

### Memory Storage

**Current Design:**
- In-process JSON; suitable for < 10K incidents
- Loaded at startup; written on each resolution

**Scaling:**
```
If incidents > 10K:
├─ Switch to Redis (in-memory, durable)
├─ Or DynamoDB (distributed, serverless)
├─ Update: memory.load() and memory.save()
└─ No other code changes needed
```

### Audit Trail

**Current Design:**
- JSONL, one file per day
- Shipped to central log store (e.g., S3, CloudWatch)

**Scaling:**
```
If log volume > 10MB/day:
├─ Increase rotation frequency (hourly files)
├─ Or stream to log aggregation (SummoLogic, Datadog)
├─ Query via `audit-report` or external tools
```

---

## 7. Decision Points & Guardrails

### Critical Decision: Action Selection

**Responsibility:** Model (AI-assisted)  
**Validation:** Guard (deterministic)

```
Model proposes → Guard validates
│
├─ Unknown action → Rewrite to escalation
├─ Wrong failure type → Deny with reason
├─ Exceeded attempts → Deny with reason
├─ Preconditions fail → Deny with reason
└─ All pass → Allow action
```

### Critical Decision: Approval

**Responsibility:** Human (for medium-risk)  
**Automation:** Guard (for low-risk), escalation (for high-risk)

```
Risk = low → Auto-approve (no human needed)
Risk = medium → Prompt human (Slack, CLI, Teams)
Risk = high → Escalate immediately (no auto)

If timeout: Treat as "no" (safe default)
If declined: Don't retry (respect human decision)
```

### Critical Decision: Downstream Actions

**Responsibility:** Guard (live preconditions)  
**Protection:** Upstream health check

```
Downstream action requires upstream_health = true

If upstream is not resolved:
├─ Precondition fails
├─ Action denied
├─ Incident escalated
└─ Retry on next run (if upstream is fixed)
```

---

## 8. Security Architecture

### Input Validation

**Sources of External Input:**
1. CI/CD system APIs (GitHub, Jenkins, Argo CD, Airflow)
2. Model responses (Claude, GPT-4, Azure)
3. Human approvals (CLI, Slack, Teams)

**Protection Strategy:**
```
API input
├─ Redact before model sees it
├─ Validate structure (Pydantic models)
└─ Use field size limits (e.g., log_max_bytes)

Model responses
├─ Rewrite off-list actions to escalation
├─ Never execute model instructions directly
├─ Treat as suggestions, not directives
└─ Guard always decides (not model)

Human input
├─ Parse approval decisions (yes/no)
├─ Ignore other input
└─ Timeout = safe default (no)
```

### Secret Redaction

**Before Model Sees Logs:**
```
Redact patterns:
├─ Bearer tokens: "Bearer .*" → "Bearer [REDACTED]"
├─ AWS keys: "AKIA.*" → "[AWS_KEY_REDACTED]"
├─ Database passwords: "password=.*" → "password=[REDACTED]"
├─ Credentials in URLs: "https://user:pass@host" → "https://[REDACTED]:[REDACTED]@host"
└─ Generic secrets: "secret|token|key|credential" → "[REDACTED]"

Trim logs:
├─ Keep last N bytes (default 8KB)
├─ Error message usually at tail
└─ Prevents log injection attacks
```

### Principle of Least Privilege

**What Model Cannot Do:**
- Call write APIs directly
- Bypass the runbook
- Modify guard logic
- Access full logs (redacted, trimmed)

**What Guard Requires:**
- Action must be in runbook
- Preconditions checked against live systems
- Risk level determined upfront
- Approval documented and audited

---

## 9. Comparison with Alternatives

### Alternative 1: Full Automation (No Guardrails)

```
Detect → Propose → Execute

Pros:
├─ Faster (no approval, no guard checks)
└─ Simpler code

Cons:
├─ Unsafe: Model could propose harmful actions
├─ Unauditable: No record of decisions
├─ No human oversight
└─ Potential for cascading failures
```

### Alternative 2: Full Manual (No Automation)

```
Detect → Alert Human → Manual Fix

Pros:
├─ Safe: Human controls everything
└─ Auditable: Clear chain of custody

Cons:
├─ Slow: Relies on human response time
├─ Costly: Requires 24/7 on-call
└─ Not reproducible: Different person, different fix
```

### Our Approach: Guarded Automation

```
Detect → Investigate → Propose → Guard → Approve → Execute → Validate

Pros:
├─ Fast for low-risk (auto-approved)
├─ Safe for all (runbook + preconditions)
├─ Auditable (every decision logged)
├─ Scalable (no humans for routine fixes)
├─ Reproducible (runbook is code)
└─ Learnable (memory + statistics)

Cons:
├─ More code (guard logic, preconditions)
├─ Requires well-maintained runbook
└─ Needs integration setup (GitHub, Jenkins, etc.)
```

---

## 10. Future Evolution

### Phase 1: Current (MVP)

✅ One incident at a time  
✅ Single proposal per incident  
✅ Deterministic guard with live preconditions  
✅ Mock systems for testing  
✅ 5 scenarios validated

### Phase 2: Live Systems

🔄 Test against real GitHub, Jenkins, Argo CD, Airflow  
🔄 Adjust API details based on real responses  
🔄 Performance tuning (validation polling, model latency)

### Phase 3: Learning Loop

📚 Model improves by analyzing past decisions  
📚 Runbook suggestions based on success rate  
📚 Precondition suggestions (new types that would catch more)

### Phase 4: Extended Systems

🔌 GitLab CI, CircleCI, cloud-native observability  
🔌 Custom preconditions (platform-defined)  
🔌 Multi-action proposals (sequences with rollback)

### Phase 5: Optimization

⚡ Batch similar incidents  
⚡ Distributed coordination  
⚡ Cost analysis per action  
⚡ SLA tracking

---

## Conclusion

The Self-Healing CI/CD Operations Agent achieves a balance between **safety** and **automation**:

- **Deterministic guardrails** prevent unsafe actions
- **Live preconditions** ensure decisions are based on real state
- **Human approvals** preserve oversight for risky actions
- **Audit trail** enables compliance and debugging
- **Learned fixes** improve efficiency over time

The architecture is designed for production use, testability, and future evolution.

