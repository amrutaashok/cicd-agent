# Demo Guide

How to run the capstone demo (Deliverable D3) in front of evaluators, and what each step should show.

## Before the demo

Run these once, from the project root, in PowerShell:

```powershell
$venv = "$env:TEMP\cicd_agent_venv"        # outside OneDrive; OneDrive locks .exe files
$env:PYTHONPATH = "$PWD\src;$PWD\scripts"
$env:PYTHONIOENCODING = "utf-8"

& "$venv\Scripts\pytest.exe" tests -q                          # expect: all tests pass
& "$venv\Scripts\python.exe" -m cicd_agent validate-runbook    # expect: runbook is valid
```

If either fails, fix it before the demo.

## Run the demo

```powershell
& "$venv\Scripts\python.exe" scripts\demo.py --pause
```

`--pause` waits for Enter between the four steps. Leave it off to run straight through. The demo takes under a minute without pauses and needs no live systems or API key. Add `--model anthropic` (or `openai`, `azure`) to use a real model; that needs the key in `.env`.

## What each step should show

### Step 1: inject failures
Writes one failure per scenario into `.scenario_state/`. Each scenario then runs against its own copy, so results do not leak between scenarios.

### Step 2: dry run
Point out that nothing changes. Lines start with `[DRY RUN]`, no GitHub issues are opened, and memory stays empty.

| Scenario | What to point at |
|---|---|
| flaky_test | Re-run proposed and allowed: doc-only commit, attempt 1 |
| code_defect | Escalation to `feature-dev`, no re-run |
| bad_deployment | Rollback allowed and waiting for approval. Jenkins and Airflow **denied**, because a dry run does not roll back and the service is still unhealthy |
| human_declines | Same as above |
| repeat_run | Both passes look the same, because a dry run records nothing. The note says so |

### Step 3: execution enabled
This is the main result. Expected summary:

| Scenario | Incidents | Resolved | Escalated | Skipped |
|---|---|---|---|---|
| flaky_test | 1 | 1 | 0 | 0 |
| code_defect | 1 | 0 | 1 | 0 |
| bad_deployment | 3 | 3 | 0 | 0 |
| human_declines | 3 | 0 | 3 | 0 |
| repeat_run | 2 | 0 | 0 | 2 |

Points to make:

- **bad_deployment.** Argo CD is handled first. The rollback is approved, executed and confirmed by the health probe. A revert follow-up issue is raised, and the agent does not revert the commit itself. Then the Jenkins rebuild and the Airflow clear are **allowed**, because the service is healthy again.
- **human_declines.** The same failures, but the approver says no. Nothing is executed. The guard refuses the Jenkins and Airflow fixes with "still unhealthy", and all three incidents escalate. A human "no" is not worked around.
- **code_defect** ends as *escalated*, not *resolved*. Handing work to a person is not counted as a fix.
- **repeat_run.** Pass 2 skips both incidents that pass 1 handled.

### Step 4: audit evidence
For each scenario, `audit-report` prints the Section 9 measures. Expect `Unauthorised: 0` everywhere, and `Policy compliance: 100%` wherever something was executed. `human_declines` shows 0 executions and 3 escalations.

## Evidence left behind (Deliverable D5)

Each run writes to `evidence/run_<timestamp>_<dryrun|execute>/`:

```
summary.md                    all scenarios, every incident
<scenario>/audit/*.jsonl      raw audit trail, one event per line
<scenario>/audit_report.md    measures plus a timeline per incident
<scenario>/memory.json        handled incidents and learned fixes
<scenario>/state/             the failures this scenario ran against
```

To inspect memory:

```powershell
& "$venv\Scripts\python.exe" -m cicd_agent memory-inspect --memory-file evidence\<run>\repeat_run\memory.json
```

## Showing the guard on its own

```powershell
& "$venv\Scripts\python.exe" -m cicd_agent guard-report --mock
```

This prints every precondition result for each injected failure. It is useful if an evaluator asks why something was denied.

## If asked about live systems

The demo uses mock adapters. The adapters for GitHub Actions, Jenkins, Argo CD and Airflow are written against their REST APIs but have not yet been run against the live stack (see "Known limitations" in `design.md`). Running live means `infra/docker-compose.yml`, the kind cluster, a filled-in `.env`, and then:

```powershell
& "$venv\Scripts\python.exe" -m cicd_agent check-connectivity
& "$venv\Scripts\python.exe" scripts\run_scenarios.py --live --model anthropic
```
