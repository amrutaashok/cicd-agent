"""
CLI entry point for the self-healing CI/CD agent.

Usage:
    python -m cicd_agent run                       # dry-run with real adapters
    python -m cicd_agent run --mock                # dry-run with mock adapters
    python -m cicd_agent run --execute             # real execution
    python -m cicd_agent run --report report.md    # write RCA report to file
    python -m cicd_agent check-connectivity        # Milestone 1 health check
    python -m cicd_agent check-connectivity --mock # mock connectivity check
    python -m cicd_agent validate-runbook          # validate runbook.yaml
    python -m cicd_agent guard-report --mock       # show policy decisions for all failures
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import click
from rich.console import Console
from rich.table import Table

console = Console()


@click.group()
def cli() -> None:
    """Self-Healing CI/CD Operations Agent."""
    pass


# ── check-connectivity ────────────────────────────────────────────────────────


@cli.command("check-connectivity")
@click.option("--mock", is_flag=True, default=False, help="Use mock adapters (no live systems)")
@click.option("--runbook", default="runbook.yaml", help="Path to runbook.yaml")
def check_connectivity(mock: bool, runbook: str) -> None:
    """Check connectivity to all configured CI/CD systems."""
    asyncio.run(_check_connectivity(runbook, use_mock=mock))


# ── validate-runbook ──────────────────────────────────────────────────────────


@cli.command("validate-runbook")
@click.option("--runbook", default="runbook.yaml", help="Path to runbook.yaml")
def validate_runbook_cmd(runbook: str) -> None:
    """Validate the runbook.yaml and report any configuration errors."""
    import yaml
    from cicd_agent.guardrails.runbook_validator import validate_runbook

    path = Path(runbook)
    if not path.exists():
        console.print(f"[red]Runbook not found: {path}[/red]")
        sys.exit(1)

    with open(path) as f:
        data = yaml.safe_load(f)

    errors = validate_runbook(data)

    if not errors:
        actions = data.get("actions", [])
        console.print(f"[bold green]Runbook is valid.[/bold green] {len(actions)} action(s) defined.")
        for a in actions:
            pc_count = len(a.get("preconditions", []))
            console.print(
                f"  [cyan]{a['id']}[/cyan]  "
                f"risk={a['risk_level']}  "
                f"approval={a['approval_mode']}  "
                f"max_attempts={a['max_attempts']}  "
                f"preconditions={pc_count}"
            )
    else:
        console.print(f"[bold red]Runbook has {len(errors)} error(s):[/bold red]")
        for e in errors:
            console.print(f"  [red]*[/red] {e}")
        sys.exit(1)


# ── guard-report ──────────────────────────────────────────────────────────────


@cli.command("guard-report")
@click.option("--mock", is_flag=True, default=False, help="Use mock adapters")
@click.option("--runbook", default="runbook.yaml", help="Path to runbook.yaml")
def guard_report(mock: bool, runbook: str) -> None:
    """Show what the policy guard would decide for all current failures."""
    asyncio.run(_guard_report(use_mock=mock, runbook_path=runbook))


# ── audit-report / memory-inspect ─────────────────────────────────────────────


@cli.command("audit-report")
@click.option("--audit-dir", default=None, help="Directory with audit_*.jsonl (default: AUDIT_DIR)")
@click.option("--output", type=click.Path(), default=None, help="Write the markdown report here")
def audit_report(audit_dir: str | None, output: str | None) -> None:
    """Summarise the audit trail and compute the policy compliance measures."""
    from cicd_agent.config import settings
    from cicd_agent.memory.audit_report import load_events, render_markdown, summarise

    directory = Path(audit_dir) if audit_dir else settings.agent.audit_dir
    events = load_events(directory)
    if not events:
        console.print(f"[yellow]No audit events found in {directory}[/yellow]")
        sys.exit(1)

    summary = summarise(events)
    pct = summary.policy_compliance_pct
    console.print(f"Audit events      : {summary.total_events} across {summary.incidents} incident(s)")
    console.print(f"Real executions   : {summary.real_executions}")
    console.print(f"Dry-run executions: {summary.dry_run_executions}")
    console.print(
        "Policy compliance : "
        + ("n/a (no real executions)" if pct is None else f"{pct:.0f}%")
    )
    console.print(f"Unauthorised      : {len(summary.unauthorised_executions)}")
    console.print(f"Escalations       : {summary.escalations}")

    if output:
        Path(output).write_text(render_markdown(events), encoding="utf-8")
        console.print(f"[green]Report written to {output}[/green]")

    if summary.unauthorised_executions:
        sys.exit(2)


@cli.command("memory-inspect")
@click.option("--memory-file", default=None, help="Path to the memory JSON (default: MEMORY_FILE)")
def memory_inspect(memory_file: str | None) -> None:
    """Show handled incidents and learned fix signatures."""
    from cicd_agent.config import settings
    from cicd_agent.memory.failure_memory import FailureMemory

    path = Path(memory_file) if memory_file else settings.agent.memory_file
    if not path.exists():
        console.print(f"[yellow]No memory file at {path}[/yellow]")
        sys.exit(1)

    memory = FailureMemory(path)

    sigs = Table(title="Learned fixes", header_style="bold cyan")
    sigs.add_column("Signature")
    sigs.add_column("Action")
    sigs.add_column("Successes", justify="right")
    sigs.add_column("Notes")
    for sig, rec in memory.signatures().items():
        sigs.add_row(sig, rec["action_id"], str(rec.get("success_count", 1)), rec.get("notes", ""))
    console.print(sigs)

    incs = Table(title="Handled incidents", header_style="bold cyan")
    incs.add_column("Incident")
    incs.add_column("Outcome")
    incs.add_column("Action")
    incs.add_column("Recorded at")
    for inc_id, rec in memory.incidents().items():
        incs.add_row(inc_id, rec["outcome"], rec.get("action_id") or "-", rec["recorded_at"])
    console.print(incs)


# ── run ───────────────────────────────────────────────────────────────────────


@cli.command("run")
@click.option("--execute", is_flag=True, default=False, help="Enable real execution (default: dry-run)")
@click.option("--mock", is_flag=True, default=False, help="Use mock adapters (reads .scenario_state/)")
@click.option("--runbook", default="runbook.yaml", help="Path to runbook.yaml")
@click.option("--report", type=click.Path(), default=None, help="Write markdown report to this file")
def run(execute: bool, mock: bool, runbook: str, report: str | None) -> None:
    """Run one detection and remediation cycle."""
    asyncio.run(_run(execute=execute, runbook_path=runbook, use_mock=mock, report_path=report))


# ── Async implementations ─────────────────────────────────────────────────────


async def _check_connectivity(runbook_path: str, use_mock: bool = False) -> None:
    if use_mock:
        from cicd_agent.adapters.mock import build_mock_adapters
        adapters = build_mock_adapters()
    else:
        from cicd_agent.cli.factory import build_adapters
        adapters = build_adapters()

    if not adapters:
        console.print("[red]No adapters configured. Check your .env file.[/red]")
        sys.exit(1)

    table = Table(title="Connectivity Check", show_header=True, header_style="bold cyan")
    table.add_column("System", style="bold")
    table.add_column("Reachable", justify="center")
    table.add_column("Latency (ms)", justify="right")
    table.add_column("Error")

    all_ok = True
    for name, adapter in adapters.items():
        result = await adapter.check_connectivity()
        reachable_str = "[green]OK[/green]" if result.reachable else "[red]FAIL[/red]"
        latency = f"{result.latency_ms:.1f}" if result.latency_ms else "--"
        error = result.error or ""
        table.add_row(name, reachable_str, latency, error)
        if not result.reachable:
            all_ok = False

    console.print(table)

    if all_ok:
        console.print("\n[bold green]All systems reachable[/bold green]")
    else:
        console.print("\n[bold red]Some systems are unreachable.[/bold red]")
        sys.exit(1)


async def _guard_report(use_mock: bool, runbook_path: str) -> None:
    from rich.table import Table as RTable
    from cicd_agent.guardrails.runbook import RunbookLoader
    from cicd_agent.guardrails.policy_guard import PolicyGuard

    runbook = RunbookLoader(Path(runbook_path))

    if use_mock:
        from cicd_agent.adapters.mock import build_mock_adapters
        adapters = build_mock_adapters()
    else:
        from cicd_agent.cli.factory import build_adapters
        adapters = build_adapters()

    guard = PolicyGuard(runbook, adapters)

    # Detect all failures
    all_events = []
    for name, adapter in adapters.items():
        try:
            events = await adapter.detect_failures()
            all_events.extend(events)
        except Exception:
            pass

    if not all_events:
        console.print("[dim]No failures detected.[/dim]")
        return

    # Import StubInvestigator from scripts/
    scripts_path = str(Path(__file__).parent.parent.parent.parent / "scripts")
    if scripts_path not in sys.path:
        sys.path.insert(0, scripts_path)
    try:
        from run_scenarios import StubInvestigator
        investigator = StubInvestigator(runbook)
    except ImportError:
        console.print("[red]Could not import StubInvestigator — run from project root[/red]")
        return

    console.rule("[bold]Policy Guard Report[/bold]")

    for event in all_events:
        adapter = adapters.get(event.system.value)
        inv_data: dict = {}
        if adapter:
            try:
                inv_data = await adapter.fetch_investigation_data(event)
            except Exception:
                pass

        investigation = await investigator.investigate(event, inv_data)
        proposed = investigation.proposed_action_id or "none"
        decision = await guard.evaluate(investigation, proposed)

        status_colour = "green" if decision.allowed else "red"
        status_str = "ALLOWED" if decision.allowed else "DENIED"

        console.print(f"\n[bold]{event.title}[/bold]")
        console.print(f"  Root cause      : {investigation.root_cause_summary}")
        console.print(f"  Proposed action : [cyan]{proposed}[/cyan]")
        console.print(f"  Policy decision : [{status_colour}]{status_str}[/{status_colour}]")
        if not decision.allowed:
            console.print(f"  Denial reason   : {decision.denial_reason}")

        if decision.precondition_results:
            tbl = RTable(show_header=True, header_style="dim", box=None, padding=(0, 1))
            tbl.add_column("Precondition type")
            tbl.add_column("Pass", justify="center")
            tbl.add_column("Reason")
            for pc in decision.precondition_results:
                passed = pc.get("passed", False)
                tbl.add_row(
                    pc.get("type", "?"),
                    "[green]OK[/green]" if passed else "[red]NO[/red]",
                    pc.get("reason", ""),
                )
            console.print(tbl)


async def _run(
    execute: bool,
    runbook_path: str,
    use_mock: bool = False,
    report_path: str | None = None,
) -> None:
    from cicd_agent.agent.investigator import Investigator
    from cicd_agent.agent.orchestrator import Orchestrator
    from cicd_agent.approvals.cli_channel import CLIApprovalChannel
    from cicd_agent.guardrails.policy_guard import PolicyGuard
    from cicd_agent.guardrails.runbook import RunbookLoader
    from cicd_agent.memory.audit_trail import AuditTrail
    from cicd_agent.memory.failure_memory import FailureMemory
    from cicd_agent.config import settings

    if not execute:
        console.print("[dim]Running in DRY-RUN mode (pass --execute to enable real changes)[/dim]")

    runbook = RunbookLoader(Path(runbook_path))

    if use_mock:
        from cicd_agent.adapters.mock import build_mock_adapters
        adapters = build_mock_adapters()
        scripts_path = str(Path(__file__).parent.parent.parent.parent / "scripts")
        if scripts_path not in sys.path:
            sys.path.insert(0, scripts_path)
        from run_scenarios import StubInvestigator
        investigator = StubInvestigator(runbook)
        console.print("[dim]Using mock adapters + stub investigator (offline mode)[/dim]")
    else:
        from cicd_agent.cli.factory import build_adapters
        from cicd_agent.agent.model_client import ModelClient
        adapters = build_adapters()
        if not adapters:
            console.print("[red]No adapters configured. Check your .env file.[/red]")
            sys.exit(1)
        model = ModelClient()
        investigator = Investigator(model, runbook)

    policy_guard = PolicyGuard(runbook, adapters)
    from cicd_agent.approvals.factory import build_approval_channel
    approval_channel = build_approval_channel()
    memory = FailureMemory(settings.agent.memory_file)
    audit = AuditTrail(settings.agent.audit_dir)

    orchestrator = Orchestrator(
        adapters=adapters,
        investigator=investigator,
        runbook=runbook,
        policy_guard=policy_guard,
        approval_channel=approval_channel,
        memory=memory,
        audit=audit,
        execute=execute,
    )

    incidents = await orchestrator.run()

    # Print RCA report
    from cicd_agent.reporting.rca_report import print_rca_report
    print_rca_report(incidents)

    # Write markdown report if requested
    if report_path and incidents:
        _write_markdown_report(incidents, Path(report_path))

    # Final summary
    console.rule("[bold]Summary[/bold]")
    resolved = sum(1 for i in incidents if i.status.value == "resolved")
    escalated = sum(1 for i in incidents if i.status.value == "escalated")
    skipped = sum(1 for i in incidents if i.status.value == "skipped")
    console.print(f"  Total    : {len(incidents)}")
    console.print(f"  Resolved : [green]{resolved}[/green]")
    console.print(f"  Escalated: [yellow]{escalated}[/yellow]")
    console.print(f"  Skipped  : [dim]{skipped}[/dim]")


def _write_markdown_report(incidents: list, path: Path) -> None:
    from datetime import datetime
    lines = [
        "# CI/CD Agent — Root-Cause Analysis Report",
        f"*Generated: {datetime.utcnow().isoformat()}Z*",
        "",
        "| Incident | System | Status | Root Cause | Action | Policy |",
        "|---|---|---|---|---|---|",
    ]
    for inc in incidents:
        inv = inc.investigation
        rc = inv.root_cause_summary if inv else "--"
        action = (inv.proposed_action_id if inv else "--") or "--"
        policy = (
            "ALLOWED" if inc.policy_decision and inc.policy_decision.allowed
            else ("DENIED" if inc.policy_decision else "--")
        )
        lines.append(
            f"| {inc.id} | {inc.failure_event.system.value} "
            f"| {inc.status.value} | {rc} | {action} | {policy} |"
        )

    lines += ["", "## Incident Detail", ""]
    for inc in incidents:
        inv = inc.investigation
        lines += [
            f"### {inc.id}",
            f"**{inc.failure_event.title}**",
            "",
            f"- **Status**: {inc.status.value}",
        ]
        if inv:
            lines += [
                f"- **Root cause**: {inv.root_cause_summary}",
                f"- **Transient**: {inv.is_transient}",
                f"- **Code defect**: {inv.is_code_defect}",
                f"- **Proposed action**: {inv.proposed_action_id}",
                f"- **Reasoning**: {inv.reasoning}",
            ]
            if inv.evidence:
                lines.append("- **Evidence**:")
                for e in inv.evidence:
                    lines.append(f"  - `{e}`")
        if inc.policy_decision:
            if inc.policy_decision.allowed:
                lines.append("- **Policy**: ALLOWED")
                for pc in inc.policy_decision.precondition_results:
                    lines.append(f"  - {pc.get('type')}: {pc.get('reason')}")
            else:
                lines.append(f"- **Policy**: DENIED — {inc.policy_decision.denial_reason}")
        if inc.escalation_issue_url:
            lines.append(f"- **Escalation issue**: {inc.escalation_issue_url}")
        lines.append("")

    path.write_text("\n".join(lines))
    console.print(f"[green]Report written to {path}[/green]")
