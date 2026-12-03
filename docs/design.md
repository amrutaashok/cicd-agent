# Design Write-up: Self-Healing CI/CD Operations Agent

**Deliverable D6** | Capstone Project | TomTom Session

---

## 1. Architecture

The agent is a Python command-line tool. One run detects failures, handles each one, and exits. It can run inside a GitHub Actions job on failure, on a schedule as a poller, or from a webhook handler.

```
CLI (click)
 └── Orchestrator                      one incident at a time, root causes first
      ├── Adapters                     one per system: detect, read, execute, validate
      ├── Investigator → model         read-only; proposes ONE action with reasoning
      ├── Policy guard                 deterministic; allow-list + live preconditions
      ├── Approval channel             CLI, Slack or Teams; silence means "no"
      ├── Validator                    polls the real system until green or gives up
      └── Memory + audit trail         dedup, learned fixes, append-only JSONL
```

The model proposes and deterministic code decides. The model never calls a write API. Its output is an action ID, some parameters and a reason. The policy guard turns that into an allow or deny decision using only the runbook and live system state.

### One incident, end to end

1. **Detect.** Each adapter returns `FailureEvent`s. The orchestrator sorts them so Argo CD (deployments) comes before GitHub Actions, Jenkins and Airflow.
2. **Skip if handled.** The incident ID is a hash of `system:external_id`, so the same failure always gets the same ID. If memory already holds it, the incident is skipped.
3. **Recall.** Memory is looked up by failure signature (`system:failure_type:job`) and the last fix that worked is passed to the model as a hint.
4. **Investigate.** The adapter fetches logs, commits and history. Secrets are redacted and logs trimmed to `AGENT_LOG_MAX_BYTES` before the model sees them.
5. **Guard.** The proposal must be in the runbook, apply to this failure type, be under its attempt limit, and pass every live precondition.
6. **Approve.** `approval_mode: human` actions go to the approval channel. A "no" or a timeout escalates.
7. **Execute.** Dry run by default. `--execute` is required for any change.
8. **Validate.** The validator polls the system and only a confirmed green result counts as fixed.
9. **Learn or escalate.** A validated fix is stored against its signature, and runbook `follow_up` steps run. Anything else becomes a GitHub issue for the owner, with the diagnosis.

---

## 2. Guardrail decisions

### Allow-list, not deny-list
A deny-list lets through any action nobody thought to list. The runbook is an allow-list: an action that is not defined, with a risk level, attempt limit and preconditions, cannot run. The investigator also rewrites any off-list proposal to an escalation before it reaches the guard, which gives a second layer of defence.

### Preconditions are checked live
The model can be wrong, and log content can be crafted to mislead it. So no precondition reads the model's output. "Is the service unhealthy?" is answered by calling the health endpoint, not by the model saying so. The same applies to the changed files of a commit (fetched from GitHub), deployment history (from Argo CD) and pipeline state (from Jenkins or Airflow).

### Fail closed
If a system cannot be reached, its precondition cannot be verified, so the action is denied and the incident escalates. Any exception inside a precondition check is treated the same way. An unknown precondition type in the runbook also fails closed.

### Root cause first, enforced by the guard
Section 7 says downstream fixes must wait for the root cause and must never work around a human "no". This is enforced in the runbook, not left to the model. `jenkins_rebuild` and `airflow_clear_task` both require `traffic_api` to be **healthy**. Running the same scenario two ways shows the effect:

- Rollback approved and validated: the service is healthy, so the rebuild and the task clear are allowed and confirmed.
- Rollback declined: the service is still returning 500s, so the guard refuses both and every incident escalates.

The model still proposes the normal fix for a downstream failure and labels it with `is_downstream_of`. The guard decides whether it may run now. An earlier version had the investigator skip downstream failures. That put a safety decision in the model's hands, and it also meant downstream failures were never fixed after a successful rollback.

### Escalation is not resolution
`escalate_to_commit_author` has `kind: escalate`. It changes no system, so the orchestrator opens the issue and ends the incident as **escalated**. Before this change it went through the execute-and-validate path and was reported as "resolved", which would have inflated the auto-resolution rate.

### A dry run changes nothing
In dry-run mode the agent opens no GitHub issues and writes nothing to memory. It prints what it would have done and records that in the audit trail. Two bugs led to this rule. Escalations used to open real issues during a dry run, and dry runs used to mark incidents as handled, so a following `--execute` run skipped them.

### Human in the loop, safe defaults
Medium- and high-risk actions must use `approval_mode: human`. The runbook validator rejects a file that breaks this rule. The CLI channel declines when there is no terminal and when the timeout passes. Slack declines on timeout. The Teams channel posts the card and takes the decision at the CLI, because an incoming webhook cannot receive replies (see trade-offs).

### Commits are never reverted automatically
After a validated rollback, the runbook's `follow_up: [revert_issue]` opens an issue that names the rolled-back revision and asks the owner to revert the commit. The agent does not touch source control.

### Data protection
`log_sanitiser.py` redacts tokens, keys, bearer headers and credentials in URLs, then keeps the tail of the log (the tail holds the error). The system prompt tells the model to treat log content as data, not instructions. Redaction is pattern-based, so a secret in an unknown format can still get through. Treat it as one layer of defence, not a guarantee.

---

## 3. Trade-offs

**One action per proposal.** The model proposes exactly one action per incident. That keeps each decision small enough to check and to audit, and it stops one bad diagnosis from triggering a chain of changes. The cost is that multi-step recovery happens across incidents rather than inside one, which is why ordering matters.

**Ordering by system, plus guard gating.** Incidents are sorted Argo CD first, then GitHub Actions, Jenkins, Airflow. This is a fixed heuristic and would misorder a cascade that starts somewhere else. Correctness does not depend on the order: if a downstream fix comes up while its upstream is still broken, the health precondition denies it. A wrong order costs an escalation that was not needed. It does not cause an unsafe action.

**No retry of a denied downstream fix in the same run.** When the rollback runs first, the downstream fixes succeed in the same run. If the order were wrong, the denied incident is escalated and marked handled, so a later run will not retry it automatically. An alternative is to defer the incident and retry it at the end of the run. That was left out to keep each incident's handling one-pass and easy to audit.

**Synchronous SDKs in a thread pool.** The Anthropic and OpenAI clients run their sync calls through `anyio.to_thread`. This avoids depending on each vendor's async client, at the cost of a thread per call. That cost does not matter at one incident at a time.

**Polling validation.** The validator polls with a linear backoff, capped at a maximum interval. Polling works the same way for every system and needs no inbound webhooks. It is slower to confirm than an event-driven approach, and it holds the run open while it waits.

**Approval timeouts decline.** A slow approver loses the automation. The run escalates rather than waits. We accept that because an approval that never arrives must not turn into an action.

**Teams via webhook only.** An incoming webhook is enough to notify, but not to collect a reply. Doing the approval in Teams needs an Azure Bot registration. The current channel posts the card to Teams for visibility and takes the decision at the CLI.

**JSONL audit files.** One append-only file per day is easy to tail, grep and ship to a log store, and it needs no database. Querying needs tooling, so `audit-report` computes the Section 9 measures from the raw files.

**Mock systems for the offline demo.** The mock adapters read injected failure files and share a `MockWorld`, so a real rollback makes later health probes return healthy, as it would on live systems. This lets the whole loop, including the cascade, run without infrastructure. The mocks prove the decision logic. They do not prove the REST calls against each real API.

---

## 4. Adding a new tool: GitLab CI

The orchestrator, guard, memory and audit code do not change. Adding GitLab CI touches five places.

**1. Adapter** (`src/cicd_agent/adapters/gitlab_ci.py`), implementing `BaseAdapter`:

```python
class GitLabCIAdapter(BaseAdapter):
    system = SystemName.GITLAB_CI

    async def detect_failures(self):
        # GET /projects/:id/pipelines?status=failed
        ...

    async def fetch_investigation_data(self, event):
        # GET /projects/:id/pipelines/:pid/jobs, then GET /jobs/:jid/trace
        # pass the trace through sanitise_log() before returning it
        ...

    async def execute_action(self, action_id, params, dry_run=True):
        if action_id != "gitlab_retry_pipeline":
            return {"success": False, "error": f"Unknown action '{action_id}'"}
        if dry_run:
            return {"success": True, "dry_run": True,
                    "message": f"[DRY RUN] Would retry pipeline {params['pipeline_id']}"}
        # POST /projects/:id/pipelines/:pid/retry
        ...

    async def validate_fix(self, event):
        # GET /projects/:id/pipelines/:pid  ->  {"healthy": status == "success", "state": status}
        ...
```

**2. Model enums** (`models.py`): add `SystemName.GITLAB_CI` and `FailureType.GITLAB_PIPELINE_FAILURE`.

**3. Config and registration**: add a `GitLabConfig` (`GITLAB_URL`, `GITLAB_TOKEN`, `GITLAB_PROJECT_ID`) in `config.py`, and register the adapter in `cli/factory.py` when `GITLAB_TOKEN` is set.

**4. Runbook entry** (`runbook.yaml`), with no code change needed for the policy:

```yaml
  - id: gitlab_retry_pipeline
    description: Retry the failed jobs of a GitLab pipeline.
    applies_to: [gitlab_pipeline_failure]
    risk_level: low
    approval_mode: auto
    max_attempts: 2
    preconditions:
      - type: service_health
        target: gitlab_ci
        description: "GitLab must be reachable."
      - type: pipeline_state
        target: gitlab_ci
        allowed_states: [failed]
        description: "Only retry a pipeline that is currently failed."
```

Add `gitlab_pipeline_failure` to `escalate_to_commit_author.applies_to` so failures that are not retryable still reach an owner.

**5. Guard hook.** The generic precondition types work unchanged, except `pipeline_state` and `files_changed`, which need to know how to read the new system. Add a `gitlab_ci` branch to `_check_pipeline_state` that reads the pipeline status. If GitLab is the source of commits, `_check_files_changed` must read changed files from the GitLab adapter instead of the GitHub one. Today it is hard-wired to GitHub. Moving `get_changed_files` behind the adapter interface would remove that special case.

Then add guard tests for the new action, following `tests/test_guard_denials.py`: it is denied when GitLab is unreachable, denied for a pipeline that is not failed, and allowed otherwise.

---

## 5. Known limitations

- **Not yet run against live systems.** The GitHub Actions, Jenkins, Argo CD and Airflow adapters are written against their REST APIs but have only been exercised through mocks. Deliverable D1 requires a live run, and some request details will need fixing then. The Argo CD rollback and the Airflow clear call are the most likely to need changes.
- **The real model is untested in the demo.** The offline runs use a rule-based stub investigator. Running with `--model anthropic|openai|azure` uses the real investigator, which has not been run end to end.
- **Run-attempt preconditions.** `run_attempt_limit` reads the attempt number from the detected event, not from a fresh API call. On live GitHub it should re-read the run before deciding.
- **Signature granularity.** Memory signatures key on the workflow or job name, so two different failures in one job share a signature. A recalled fix is only a hint to the model, and the guard still applies, so this affects the quality of the hint, not safety.
