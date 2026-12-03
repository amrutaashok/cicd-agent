"""
Scenario injection script — Milestone 2 / Deliverable D3.

Creates real failures on the live systems so the agent has something to detect.
Run this BEFORE running the agent in dry-run or execution mode.

Usage:
    python scripts/inject_scenarios.py --scenario flaky_test
    python scripts/inject_scenarios.py --scenario code_defect
    python scripts/inject_scenarios.py --scenario bad_deployment
    python scripts/inject_scenarios.py --scenario all

Each scenario writes a marker file into .scenario_state/ so the agent and
the validator can read which failures are currently active.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

# Allow running from project root without installing
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import httpx
from rich.console import Console
from rich.panel import Panel

console = Console()
STATE_DIR = Path(".scenario_state")


# ── Helpers ───────────────────────────────────────────────────────────────────


def _write_state(scenario: str, data: dict) -> None:
    STATE_DIR.mkdir(exist_ok=True)
    path = STATE_DIR / f"{scenario}.json"
    path.write_text(json.dumps({**data, "injected_at": datetime.utcnow().isoformat()}, indent=2))
    console.print(f"  [dim]State written → {path}[/dim]")


def _clear_state(scenario: str) -> None:
    path = STATE_DIR / f"{scenario}.json"
    if path.exists():
        path.unlink()


# ── Scenario: flaky test ──────────────────────────────────────────────────────


async def inject_flaky_test() -> None:
    """
    Simulates a flaky test failure on a documentation-only commit.

    What happens:
    - Creates a GitHub Actions workflow failure marker with run_attempt=1
      and a commit that only changes README.md (non-code file).
    - The agent should detect this, classify it as transient, and propose
      github_rerun_failed_jobs.

    In a real environment this would be triggered by pushing a doc-only commit
    to a branch with a timing-sensitive test. Here we write the state so the
    mock adapter or the real adapter can find it.
    """
    console.print("[yellow]Injecting: Flaky test scenario[/yellow]")

    # For the mock mode, write state that the scenario runner will read
    _write_state("flaky_test", {
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "mock-run-flaky-001",
        "title": "Workflow 'CI' failed on docs/update-readme branch",
        "details": {
            "run_id": "mock-run-flaky-001",
            "run_attempt": 1,
            "workflow_name": "CI",
            "branch": "docs/update-readme",
            "conclusion": "failure",
            "html_url": "https://github.com/example/traffic-api/actions/runs/mock-flaky-001",
        },
        "commit_sha": "aabbccdd",
        "commit_author": "docs-contributor",
        "changed_files": ["README.md", "docs/api-reference.md"],
        "log_tail": (
            "Run pytest tests/\n"
            "FAILED tests/test_traffic_api.py::test_probe_latency - "
            "AssertionError: 523ms > 500ms threshold (flaky timing test)\n"
            "1 failed in 12.34s"
        ),
    })

    console.print("  [green]✓ Flaky test scenario injected[/green]")
    console.print("  Expected: agent re-runs failed jobs (low risk, auto-approved)")


# ── Scenario: code defect ─────────────────────────────────────────────────────


async def inject_code_defect() -> None:
    """
    Simulates a CI failure caused by a genuine code change.

    The commit changes src/traffic_api/router.py — a business logic file.
    The agent must NOT re-run; it must escalate to the commit author.
    """
    console.print("[yellow]Injecting: Code defect scenario[/yellow]")

    _write_state("code_defect", {
        "system": "github_actions",
        "failure_type": "github_actions_failure",
        "external_id": "mock-run-defect-002",
        "title": "Workflow 'CI' failed on feature/probe-filter branch",
        "details": {
            "run_id": "mock-run-defect-002",
            "run_attempt": 1,
            "workflow_name": "CI",
            "branch": "feature/probe-filter",
            "conclusion": "failure",
            "html_url": "https://github.com/example/traffic-api/actions/runs/mock-defect-002",
        },
        "commit_sha": "deadbeef",
        "commit_author": "feature-dev",
        "changed_files": ["src/traffic_api/router.py", "tests/test_router.py"],
        "log_tail": (
            "Run pytest tests/\n"
            "FAILED tests/test_router.py::test_probe_filter_returns_empty_on_no_match\n"
            "AssertionError: expected [] but got [{'probe_id': 'p1', 'speed': 0}]\n"
            "The filter logic in router.py:47 is inverting the condition.\n"
            "1 failed in 8.12s"
        ),
    })

    console.print("  [green]✓ Code defect scenario injected[/green]")
    console.print("  Expected: agent escalates to 'feature-dev' (no re-run)")


# ── Scenario: bad deployment cascade ─────────────────────────────────────────


async def inject_bad_deployment() -> None:
    """
    Simulates a bad deployment: service passes unit tests but returns HTTP 500s
    in production. This cascades to Jenkins smoke checks and an Airflow task.

    Three failures are injected across three systems:
    1. Argo CD app is Degraded
    2. Jenkins smoke check job is FAILURE
    3. Airflow task fetch_probe_data is failed
    """
    console.print("[yellow]Injecting: Bad deployment cascade scenario[/yellow]")

    # 1. Argo CD — degraded health
    _write_state("bad_deployment_argocd", {
        "system": "argocd",
        "failure_type": "bad_deployment",
        "external_id": "traffic-api",
        "title": "Argo CD app 'traffic-api' is Degraded",
        "details": {
            "app_name": "traffic-api",
            "health_status": "Degraded",
            "health_message": "Service returned HTTP 500 (error rate 45%)",
            "sync_status": "Synced",
            "revision": "v2.1.0",
        },
        "deployment_history": [
            {"id": 1, "revision": "v2.0.0", "deployed_at": "2026-11-27T10:00:00Z"},
            {"id": 2, "revision": "v2.1.0", "deployed_at": "2026-11-28T09:00:00Z"},
        ],
        "service_health": {
            "healthy": False,
            "status_code": 500,
            "error_rate_pct": 45.2,
            "p95_latency_ms": 2300,
        },
    })

    # 2. Jenkins — smoke check failure (downstream of the bad deployment)
    _write_state("bad_deployment_jenkins", {
        "system": "jenkins",
        "failure_type": "jenkins_failure",
        "external_id": "smoke-check#42",
        "title": "Jenkins job 'smoke-check' build #42 FAILURE",
        "details": {
            "job_name": "smoke-check",
            "job_url": "http://jenkins:8080/job/smoke-check/",
            "build_number": 42,
            "result": "FAILURE",
            "build_url": "http://jenkins:8080/job/smoke-check/42/",
        },
        "log_tail": (
            "Running smoke checks against http://traffic-api:8000\n"
            "GET /health → HTTP 500\n"
            "SMOKE CHECK FAILED: health endpoint returned 500\n"
            "Build result: FAILURE"
        ),
        "is_downstream_of": "traffic-api",
    })

    # 3. Airflow — task failed because traffic-api is down
    _write_state("bad_deployment_airflow", {
        "system": "airflow",
        "failure_type": "airflow_task_failure",
        "external_id": "traffic_probe_pipeline/scheduled__2026-11-28/fetch_probe_data",
        "title": "Airflow task 'fetch_probe_data' in run 'scheduled__2026-11-28' failed",
        "details": {
            "dag_id": "traffic_probe_pipeline",
            "run_id": "scheduled__2026-11-28",
            "task_id": "fetch_probe_data",
            "state": "failed",
            "execution_date": "2026-11-28T00:00:00+00:00",
            "try_number": 1,
        },
        "log_tail": (
            "[2026-11-28 09:05:12] INFO - Fetching probe data from http://traffic-api:8000/probes\n"
            "[2026-11-28 09:05:13] ERROR - HTTPError: 500 Server Error\n"
            "[2026-11-28 09:05:13] ERROR - Task failed with exception: HTTPError\n"
        ),
        "is_downstream_of": "traffic-api",
    })

    console.print("  [green]✓ Bad deployment cascade injected across 3 systems[/green]")
    console.print("  Expected: agent detects root cause in Argo CD, proposes rollback")
    console.print("           Jenkins and Airflow failures are handled AFTER rollback")


# ── Scenario: repeat run ──────────────────────────────────────────────────────


async def inject_repeat_run() -> None:
    """Write scenarios that have already been handled — the agent must skip them."""
    console.print("[yellow]Injecting: Repeat run scenario[/yellow]")
    # The flaky_test scenario state already exists from a previous run;
    # we also need a memory entry saying it was handled.
    # The scenario runner handles this by pre-populating memory.
    _write_state("repeat_run", {
        "note": "Memory should contain flaky_test as already handled.",
        "pre_populate_memory": True,
    })
    console.print("  [green]✓ Repeat run scenario state written[/green]")
    console.print("  Expected: agent skips already-handled incidents")


# ── List and clear ────────────────────────────────────────────────────────────


def list_active() -> None:
    if not STATE_DIR.exists() or not list(STATE_DIR.glob("*.json")):
        console.print("[dim]No active scenario state.[/dim]")
        return
    for f in STATE_DIR.glob("*.json"):
        data = json.loads(f.read_text())
        console.print(f"  [cyan]{f.stem}[/cyan] — {data.get('title', data.get('note', ''))}")


def clear_all() -> None:
    if STATE_DIR.exists():
        for f in STATE_DIR.glob("*.json"):
            f.unlink()
    console.print("[green]All scenario state cleared.[/green]")


# ── Entry point ───────────────────────────────────────────────────────────────


SCENARIOS = {
    "flaky_test": inject_flaky_test,
    "code_defect": inject_code_defect,
    "bad_deployment": inject_bad_deployment,
    "repeat_run": inject_repeat_run,
}


async def main() -> None:
    parser = argparse.ArgumentParser(description="Inject CI/CD failure scenarios")
    parser.add_argument(
        "--scenario",
        choices=list(SCENARIOS.keys()) + ["all", "list", "clear"],
        required=True,
        help="Which scenario to inject",
    )
    args = parser.parse_args()

    console.print(Panel("[bold cyan]CI/CD Agent — Scenario Injector[/bold cyan]", expand=False))

    if args.scenario == "list":
        list_active()
    elif args.scenario == "clear":
        clear_all()
    elif args.scenario == "all":
        for name, fn in SCENARIOS.items():
            await fn()
            console.print()
    else:
        await SCENARIOS[args.scenario]()


if __name__ == "__main__":
    asyncio.run(main())
