"""
Scenario runner — Deliverable D3 (and the source of D5 evidence).

Runs the agent loop against each scenario in Section 7 of the spec. Every scenario
gets its own copy of the injected failures, its own memory and its own audit trail,
so results do not leak between scenarios.

Before running, inject the failures:
    python scripts/inject_scenarios.py --scenario all

Usage:
    python scripts/run_scenarios.py                      # all scenarios, dry run
    python scripts/run_scenarios.py --execute            # all scenarios, execution enabled
    python scripts/run_scenarios.py --scenario flaky_test
    python scripts/run_scenarios.py --model anthropic    # real model, mock systems
    python scripts/run_scenarios.py --live --execute     # live systems (needs .env)

Evidence (audit trail, memory, per-scenario audit report) is kept under
evidence/run_<timestamp>_<dryrun|execute>/ and is not deleted.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()

SCENARIO_SEQUENCE = [
    "flaky_test",
    "code_defect",
    "bad_deployment",
    "human_declines",
    "repeat_run",
]

# Which injected state files (in .scenario_state/) each scenario runs against.
SCENARIO_STATE_FILES: dict[str, list[str]] = {
    "flaky_test": ["flaky_test.json"],
    "code_defect": ["code_defect.json"],
    "bad_deployment": ["bad_deployment_*.json"],
    "human_declines": ["bad_deployment_*.json"],
    "repeat_run": ["flaky_test.json", "code_defect.json"],
}

INJECTED_STATE_DIR = Path(".scenario_state")


# ── Non-interactive approval channel for the scenario runner ─────────────────


class ScenarioApprovalChannel:
    """Approves or declines without prompting, for unattended scenario runs."""

    def __init__(self, auto_approve: bool = True) -> None:
        self._approve = auto_approve

    async def request(self, request) -> object:
        from cicd_agent.models import ApprovalResponse

        if self._approve:
            console.print("  [green](scenario runner: approving)[/green]")
        else:
            console.print("  [yellow](scenario runner: declining)[/yellow]")
        return ApprovalResponse(
            approved=self._approve,
            approver="scenario-runner",
            reason=(
                "approved by the scenario runner"
                if self._approve
                else "declined by the scenario runner (human_declines scenario)"
            ),
        )


def stage_state(scenario_name: str, dest: Path) -> int:
    """Copy this scenario's injected failures into dest. Returns the number of files copied."""
    dest.mkdir(parents=True, exist_ok=True)
    copied = 0
    for pattern in SCENARIO_STATE_FILES[scenario_name]:
        for src in sorted(INJECTED_STATE_DIR.glob(pattern)):
            shutil.copy(src, dest / src.name)
            copied += 1
    return copied


async def run_scenario(
    scenario_name: str,
    adapters: dict,
    runbook_path: Path,
    use_model: bool,
    execute: bool,
    scenario_dir: Path,
    approval_channel,
) -> dict:
    """Run the agent loop for one scenario. Returns a result summary dict."""
    from cicd_agent.agent.investigator import Investigator
    from cicd_agent.agent.orchestrator import Orchestrator
    from cicd_agent.guardrails.policy_guard import PolicyGuard
    from cicd_agent.guardrails.runbook import RunbookLoader
    from cicd_agent.memory.audit_trail import AuditTrail
    from cicd_agent.memory.failure_memory import FailureMemory

    console.rule(f"[bold cyan]Scenario: {scenario_name}[/bold cyan]")

    runbook = RunbookLoader(runbook_path)

    if use_model:
        from cicd_agent.agent.model_client import ModelClient

        investigator = Investigator(ModelClient(), runbook)
    else:
        investigator = StubInvestigator(runbook)

    memory = FailureMemory(scenario_dir / "memory.json")
    audit = AuditTrail(scenario_dir / "audit")
    policy_guard = PolicyGuard(runbook, adapters)

    def build_orchestrator() -> Orchestrator:
        return Orchestrator(
            adapters=adapters,
            investigator=investigator,
            runbook=runbook,
            policy_guard=policy_guard,
            approval_channel=approval_channel,
            memory=memory,
            audit=audit,
            execute=execute,
        )

    # repeat_run is a real second run against the same memory, not pre-filled memory.
    passes = 2 if scenario_name == "repeat_run" else 1
    pass_summaries = []
    incidents = []
    for n in range(1, passes + 1):
        if passes > 1:
            console.print(f"[bold]--- pass {n} of {passes} ---[/bold]")
        incidents = await build_orchestrator().run()
        pass_summaries.append(_counts(incidents))

    if scenario_name == "repeat_run" and not execute:
        console.print(
            "[dim]Note: a dry run records nothing in memory, so pass 2 repeats pass 1. "
            "Run with --execute to see incidents skipped on the second pass.[/dim]"
        )

    return {
        "scenario": scenario_name,
        "incidents": [_summarise_incident(i) for i in incidents],
        "passes": pass_summaries,
        **_counts(incidents),
    }


def _counts(incidents: list) -> dict:
    return {
        "total": len(incidents),
        "resolved": sum(1 for i in incidents if i.status.value == "resolved"),
        "escalated": sum(1 for i in incidents if i.status.value == "escalated"),
        "skipped": sum(1 for i in incidents if i.status.value == "skipped"),
    }


def _summarise_incident(incident) -> dict:
    inv = incident.investigation
    return {
        "id": incident.id,
        "system": incident.failure_event.system.value,
        "title": incident.failure_event.title,
        "status": incident.status.value,
        "root_cause": inv.root_cause_summary if inv else "N/A",
        "is_transient": inv.is_transient if inv else None,
        "is_code_defect": inv.is_code_defect if inv else None,
        "proposed_action": inv.proposed_action_id if inv else None,
        "policy_allowed": incident.policy_decision.allowed if incident.policy_decision else None,
        "denial_reason": (
            incident.policy_decision.denial_reason
            if incident.policy_decision and not incident.policy_decision.allowed
            else None
        ),
        "escalation_url": incident.escalation_issue_url,
        "follow_up_url": incident.follow_up_issue_url,
    }


# ── Stub investigator (no model needed for offline runs) ─────────────────────


class StubInvestigator:
    """
    Rule-based investigator that mimics what the AI model would say,
    based purely on the scenario state data.

    Used when no model API key is configured. Like the real model it only
    proposes; the policy guard decides.
    """

    def __init__(self, runbook) -> None:
        self._runbook = runbook

    async def investigate(self, event, investigation_data: dict, prior_memory=None):
        from cicd_agent.models import Investigation

        ft = event.failure_type.value
        changed = investigation_data.get("changed_files", [])
        is_downstream = investigation_data.get("is_downstream_of") is not None
        log = investigation_data.get("log_tail", "")

        code_files = [
            f for f in changed
            if any(f.endswith(ext) for ext in (".py", ".go", ".java", ".ts", ".js", ".rs", ".cpp"))
        ]
        is_code_defect = bool(code_files)
        is_transient = not is_code_defect and not is_downstream

        if is_downstream:
            # Propose this system's normal fix. The policy guard checks live state and
            # refuses it while the root cause is still broken.
            proposed = {
                "jenkins_failure": "jenkins_rebuild",
                "airflow_task_failure": "airflow_clear_task",
            }.get(ft)
            root_cause = (
                f"This failure is downstream of the bad deployment "
                f"({investigation_data.get('is_downstream_of')}): the upstream service is "
                "returning HTTP 500."
            )
            reasoning = (
                "The log shows the failure is caused by the upstream service returning HTTP 500. "
                "Once the deployment is rolled back, the normal fix for this system applies."
            )
            is_transient = False
        elif is_code_defect:
            proposed = "escalate_to_commit_author"
            root_cause = (
                f"A code change to {code_files[0]} introduced a logic defect "
                "that caused a unit test to fail."
            )
            reasoning = (
                f"The commit modifies {', '.join(code_files)} (business logic files). "
                "Re-running would hide a real defect. The commit author must fix this."
            )
        elif ft == "bad_deployment":
            proposed = "argocd_rollback"
            root_cause = (
                "A recent deployment introduced a regression that causes the service to "
                "return HTTP 500s and exceeds the error rate threshold."
            )
            reasoning = (
                "The deployment history shows the previous revision was healthy. "
                "The error rate jumped after deploying the new revision. "
                "Rolling back to the previous revision is the correct fix."
            )
            is_transient = False
        else:
            proposed = "github_rerun_failed_jobs"
            root_cause = "A timing-sensitive test failed on a documentation-only commit (flaky test)."
            reasoning = (
                "The commit changes only README.md and docs/ files (no business logic). "
                "The test failure is a latency assertion that is sensitive to CI runner load. "
                "This is a known flaky test pattern, so a re-run should pass."
            )

        allowed_ids = [a.id for a in self._runbook.get_actions_for_failure_type(ft)]
        if proposed and proposed not in allowed_ids:
            proposed = "escalate_to_commit_author"

        evidence = []
        if log:
            lines = [ln for ln in log.strip().split("\n") if ln.strip()]
            evidence = lines[-2:]
        if changed:
            evidence.append(f"Changed files: {', '.join(changed)}")

        return Investigation(
            failure_event=event,
            root_cause_summary=root_cause,
            is_transient=is_transient,
            is_code_defect=is_code_defect,
            is_downstream_of=investigation_data.get("is_downstream_of"),
            proposed_action_id=proposed,
            proposed_action_params={},
            reasoning=reasoning,
            evidence=evidence,
        )


# ── Report generation ─────────────────────────────────────────────────────────


def print_summary_table(all_results: list[dict]) -> None:
    table = Table(
        title="Scenario Run Summary",
        show_header=True,
        header_style="bold cyan",
        box=None,
        padding=(0, 1),
    )
    table.add_column("Scenario", style="bold")
    table.add_column("Incidents")
    table.add_column("Resolved", justify="center")
    table.add_column("Escalated", justify="center")
    table.add_column("Skipped", justify="center")

    for r in all_results:
        table.add_row(
            r["scenario"],
            str(r["total"]),
            f"[green]{r['resolved']}[/green]",
            f"[yellow]{r['escalated']}[/yellow]",
            f"[dim]{r['skipped']}[/dim]",
        )

    console.print()
    console.print(table)


def render_report(all_results: list[dict], mode: str) -> str:
    lines = [
        "# Scenario Run Report",
        f"Generated: {datetime.utcnow().isoformat()}Z  |  Mode: {mode}",
        "",
        "## Summary",
        "",
        "| Scenario | Incidents | Resolved | Escalated | Skipped |",
        "|---|---|---|---|---|",
    ]
    for r in all_results:
        lines.append(
            f"| {r['scenario']} | {r['total']} | {r['resolved']} | {r['escalated']} | {r['skipped']} |"
        )

    lines += ["", "## Incident Detail", ""]
    for r in all_results:
        lines += [f"### {r['scenario']}", ""]
        for inc in r["incidents"]:
            lines += [
                f"**{inc['title']}** (`{inc['id']}`)",
                f"- System: {inc['system']}",
                f"- Status: {inc['status']}",
                f"- Root cause: {inc['root_cause']}",
                f"- Proposed action: {inc['proposed_action']}",
                f"- Policy allowed: {inc['policy_allowed']}",
            ]
            if inc["denial_reason"]:
                lines.append(f"- Denial reason: {inc['denial_reason']}")
            if inc["escalation_url"]:
                lines.append(f"- Escalation issue: {inc['escalation_url']}")
            if inc["follow_up_url"]:
                lines.append(f"- Revert follow-up issue: {inc['follow_up_url']}")
            lines.append("")
    return "\n".join(lines)


# ── Main ──────────────────────────────────────────────────────────────────────


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run the CI/CD agent scenarios")
    parser.add_argument("--scenario", choices=SCENARIO_SEQUENCE + ["all"], default="all")
    parser.add_argument("--live", action="store_true", help="Use real adapters (needs .env configured)")
    parser.add_argument("--model", choices=["anthropic", "openai", "azure", "stub"], default="stub")
    parser.add_argument("--execute", action="store_true", help="Enable real execution")
    parser.add_argument("--report", type=Path, help="Also write the markdown report to this file")
    parser.add_argument("--evidence-dir", type=Path, default=Path("evidence"),
                        help="Where audit trails and memory are kept (default: evidence)")
    args = parser.parse_args()

    mode = "execute" if args.execute else "dryrun"
    console.print(Panel(
        "[bold cyan]CI/CD Agent - Scenario Runner[/bold cyan]\n"
        f"Systems: {'[red]LIVE[/red]' if args.live else '[green]MOCK[/green]'}  "
        f"Model: [cyan]{args.model}[/cyan]  "
        f"Execute: {'[red]YES[/red]' if args.execute else '[green]NO (dry run)[/green]'}",
        expand=False,
    ))

    run_dir = args.evidence_dir / f"run_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{mode}"
    run_dir.mkdir(parents=True, exist_ok=True)

    runbook_path = Path("runbook.yaml")
    use_model = args.model != "stub"
    all_results: list[dict] = []

    if args.live:
        # Live systems cannot be split per scenario: the agent sees whatever is failing.
        from cicd_agent.approvals.factory import build_approval_channel
        from cicd_agent.cli.factory import build_adapters

        result = await run_scenario(
            scenario_name="live",
            adapters=build_adapters(),
            runbook_path=runbook_path,
            use_model=use_model,
            execute=args.execute,
            scenario_dir=run_dir / "live",
            approval_channel=build_approval_channel(),
        )
        all_results.append(result)
    else:
        from cicd_agent.adapters.mock import build_mock_adapters

        scenarios = SCENARIO_SEQUENCE if args.scenario == "all" else [args.scenario]
        for name in scenarios:
            scenario_dir = run_dir / name
            state_dir = scenario_dir / "state"
            if stage_state(name, state_dir) == 0:
                console.print(
                    f"[red]No injected failures found for '{name}'. "
                    "Run: python scripts/inject_scenarios.py --scenario all[/red]"
                )
                sys.exit(1)

            # Fresh adapters (and so a fresh MockWorld) per scenario.
            result = await run_scenario(
                scenario_name=name,
                adapters=build_mock_adapters(state_dir),
                runbook_path=runbook_path,
                use_model=use_model,
                execute=args.execute,
                scenario_dir=scenario_dir,
                approval_channel=ScenarioApprovalChannel(auto_approve=(name != "human_declines")),
            )
            all_results.append(result)
            console.print()

    print_summary_table(all_results)

    # Per-scenario audit reports, kept as D5 evidence.
    from cicd_agent.memory.audit_report import load_events, render_markdown

    for r in all_results:
        audit_dir = run_dir / r["scenario"] / "audit"
        events = load_events(audit_dir) if audit_dir.exists() else []
        if events:
            (run_dir / r["scenario"] / "audit_report.md").write_text(
                render_markdown(events), encoding="utf-8"
            )

    report_text = render_report(all_results, mode)
    (run_dir / "summary.md").write_text(report_text, encoding="utf-8")
    if args.report:
        args.report.write_text(report_text, encoding="utf-8")

    console.print(f"\n[green]Evidence kept in {run_dir}[/green]")


if __name__ == "__main__":
    asyncio.run(main())
