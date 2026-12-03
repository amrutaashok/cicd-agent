# Self-Healing CI/CD Operations

> Reducing pipeline and deployment downtime with a guarded, AI-assisted remediation agent.
> TomTom Capstone Project — 2026

## Overview

This agent monitors GitHub Actions, Jenkins, Argo CD and Apache Airflow from one place. When a failure is detected it uses an AI model to identify the root cause, checks the proposed fix against a versioned runbook, waits for human approval on medium-risk actions, executes the fix, validates the result, and escalates everything it cannot safely handle.

**The AI model proposes. Deterministic code decides.**

---

## Architecture

```
Detect → Recall memory → Investigate (read-only) → Propose one action
       → Policy guard → Human approval (medium risk) → Execute
       → Validate → Learn or escalate
```

### Components

| Package | Responsibility |
|---|---|
| `agent/` | Orchestration loop and AI model client |
| `adapters/` | One adapter per CI/CD system (GitHub Actions, Jenkins, Argo CD, Airflow) |
| `guardrails/` | Runbook loader, policy guard, precondition checker |
| `memory/` | Failure signature store and audit trail |
| `approvals/` | Human-in-the-loop (CLI, Slack, Teams) |
| `cli/` | Entry point and configuration |
| `tests/` | Offline tests for guard, escalation and adapter logic |
| `runbook.yaml` | Every allowed action with risk level, approval mode, attempt limit and preconditions |

---

## Quick Start

### Prerequisites

- Python 3.11+
- Docker + kind (for local Kubernetes)
- API key for Anthropic Claude, OpenAI or Azure OpenAI

### Install

```bash
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/Mac
source .venv/bin/activate

pip install -e ".[dev]"
```

### Configure

```bash
cp .env.example .env
# Edit .env with your API keys and system URLs
```

### Run (dry-run mode — default)

```bash
python -m cicd_agent run
```

### Run with execution enabled

```bash
python -m cicd_agent run --execute
```

### Check connectivity to all systems

```bash
python -m cicd_agent check-connectivity
```

---

## Runbook

All allowed actions are defined in `runbook.yaml`. Platform teams change behaviour by editing that file — no application code changes needed.

Each entry specifies:
- `risk_level`: `low` | `medium` | `high`
- `approval_mode`: `auto` | `human`
- `max_attempts`: integer
- `preconditions`: list of live checks that must pass before the action runs

---

## Scenarios

| Scenario | Expected outcome |
|---|---|
| Flaky test | Automatic re-run/rebuild, confirmed green |
| Code defect | No re-run; escalated to commit author with diagnosis |
| Bad deployment cascade | Rollback (after approval) + revert follow-up issue → Jenkins rebuild → Airflow task cleared |
| Human declines rollback | Full escalation; downstream fixes refused by the guard |
| Repeat run | Already-handled incidents skipped |

---

## Safety Guarantees

- **Allow-list only**: only runbook-defined actions can execute
- **Live preconditions**: checked against real systems, never the model's description
- **Fail closed**: unreachable system = action denied
- **Human in the loop**: medium-risk actions require explicit approval; unattended runs default to "no"
- **Dry run by default**: `--execute` flag required for real changes
- **Data protection**: secrets redacted and logs trimmed before reaching the model
- **Idempotent**: each incident is handled once

---

## Milestones

1. ✅ Environment setup and connectivity checks
2. ✅ Detection and read-only investigation (dry-run RCA)
3. ✅ Runbook + policy guard with live preconditions
4. ✅ Execution, approval, validation, full scenario set
5. ✅ Memory, audit trail, escalation, tests, design write-up
6. ⏳ Final demo: runs offline against mock systems; not yet run against the live stack

---

## Demo

```bash
python scripts/demo.py --pause
```

See `docs/demo_guide.md` for what each step shows and the expected results.

## Other commands

```bash
python -m cicd_agent validate-runbook                    # check runbook.yaml
python -m cicd_agent guard-report --mock                 # every precondition result
python -m cicd_agent audit-report --audit-dir <dir>      # Section 9 policy measures
python -m cicd_agent memory-inspect --memory-file <file> # learned fixes, handled incidents
```

---

## Documentation

| Document | Purpose |
|---|---|
| [docs/design.md](docs/design.md) | High-level design & architecture overview |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Deep dive into system architecture, data flows, decision trees |
| [docs/IMPLEMENTATION.md](docs/IMPLEMENTATION.md) | Module reference, data models, API details, testing |
| [docs/demo_guide.md](docs/demo_guide.md) | Running and understanding the demo scenarios |
| [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md) | Development workflow, code style, testing guidelines |

---

## Deliverables

| # | Deliverable | Location | Status |
|---|---|---|---|
| D1 | Working agent | `src/cicd_agent/` | Built; adapters not yet run against live systems |
| D2 | Runbook | `runbook.yaml` | Done |
| D3 | Scenario demo | `scripts/demo.py`, `scripts/run_scenarios.py` | Done (mock systems) |
| D4 | Automated tests | `tests/` | Done |
| D5 | Audit evidence | `evidence/run_<timestamp>_<mode>/` | Produced by each demo run |
| D6 | Design write-up | `docs/design.md` | Done |

---

## GitHub Workflows

Automated workflows run on every push and PR:

| Workflow | Trigger | Purpose |
|---|---|---|
| [Tests](/.github/workflows/tests.yml) | Push, PR | Run unit tests & linting on Python 3.11, 3.12 |
| [CI](/.github/workflows/ci.yml) | Push, PR | Full validation, tests, security scan, demo |
| [Demo](/.github/workflows/demo.yml) | Manual (workflow_dispatch) | Run demo with real or stub model, collect evidence |
| [Release](/.github/workflows/release.yml) | Tag push | Build, validate, release to GitHub & PyPI |

---

## Contributing

Contributions are welcome! See [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md) for:

- Development setup
- Code style guidelines
- Testing requirements
- Commit message conventions
- Pull request process
- How to add new systems or preconditions

---

## License

[License details here]

---

## Contact

**Author:** Amruta Wasare  
**Email:** awasare@tomtom.com  
**Institution:** TomTom AI Training Program
