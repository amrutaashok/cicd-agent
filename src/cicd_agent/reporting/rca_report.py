"""
Rich-formatted root-cause analysis report.

Printed after the investigation phase in both dry-run and execution modes.
"""

from __future__ import annotations

from rich.columns import Columns
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from cicd_agent.models import Incident, IncidentStatus

console = Console()

_STATUS_COLOUR = {
    IncidentStatus.RESOLVED: "green",
    IncidentStatus.ESCALATED: "yellow",
    IncidentStatus.SKIPPED: "dim",
    IncidentStatus.OPEN: "white",
    IncidentStatus.INVESTIGATING: "cyan",
    IncidentStatus.AWAITING_APPROVAL: "yellow",
    IncidentStatus.EXECUTING: "blue",
}


def print_incident_detail(incident: Incident) -> None:
    """Print a detailed panel for one incident."""
    inv = incident.investigation
    status_colour = _STATUS_COLOUR.get(incident.status, "white")

    # Header table
    meta = Table(show_header=False, box=None, padding=(0, 1))
    meta.add_row("[bold]Incident[/bold]", incident.id)
    meta.add_row("[bold]System[/bold]", incident.failure_event.system.value)
    meta.add_row("[bold]Failure[/bold]", incident.failure_event.title)
    meta.add_row(
        "[bold]Status[/bold]",
        f"[{status_colour}]{incident.status.value.upper()}[/{status_colour}]",
    )

    if inv:
        meta.add_row("[bold]Root cause[/bold]", inv.root_cause_summary)
        meta.add_row(
            "[bold]Transient[/bold]",
            "[green]yes[/green]" if inv.is_transient else "[red]no[/red]",
        )
        meta.add_row(
            "[bold]Code defect[/bold]",
            "[red]yes[/red]" if inv.is_code_defect else "[green]no[/green]",
        )
        if inv.is_downstream_of:
            meta.add_row("[bold]Downstream of[/bold]", inv.is_downstream_of)
        if inv.proposed_action_id:
            meta.add_row("[bold]Proposed action[/bold]", inv.proposed_action_id)

    if incident.policy_decision:
        pd = incident.policy_decision
        allowed_str = "[green]ALLOWED[/green]" if pd.allowed else "[red]DENIED[/red]"
        meta.add_row("[bold]Policy[/bold]", allowed_str)
        if pd.denial_reason:
            meta.add_row("[bold]Denial reason[/bold]", pd.denial_reason)

    if incident.approval:
        a = incident.approval
        meta.add_row(
            "[bold]Approval[/bold]",
            f"[green]YES[/green] by {a.approver}" if a.approved else f"[red]NO[/red] — {a.reason}",
        )

    if incident.execution:
        e = incident.execution
        meta.add_row(
            "[bold]Execution[/bold]",
            f"[dim][DRY RUN][/dim] {e.output.get('message', '')}"
            if e.dry_run
            else (
                f"[green]success[/green]: {e.output.get('message', '')}"
                if e.success
                else f"[red]failed[/red]: {e.error}"
            ),
        )

    if incident.validation:
        v = incident.validation
        meta.add_row(
            "[bold]Validation[/bold]",
            "[green]✓ Healthy[/green]" if v.validated else f"[red]✗ {v.actual_state}[/red]",
        )

    if incident.escalation_issue_url:
        meta.add_row("[bold]Escalation[/bold]", incident.escalation_issue_url)

    # Reasoning and evidence
    reasoning_text = ""
    if inv and inv.reasoning:
        reasoning_text = f"\n[dim]Reasoning:[/dim] {inv.reasoning}"
    if inv and inv.evidence:
        reasoning_text += "\n[dim]Evidence:[/dim]\n"
        for e in inv.evidence[:3]:
            reasoning_text += f"  • {e}\n"

    console.print(
        Panel(
            Text.from_markup(meta.__rich_console__(console, console.options).__next__().__str__())
            if False
            else meta,
            title=f"[bold]Incident {incident.id}[/bold]",
            border_style=status_colour,
        )
    )

    if reasoning_text:
        console.print(f"  {reasoning_text.strip()}")
    console.print()


def print_rca_report(incidents: list[Incident]) -> None:
    """Print the full RCA report for a list of incidents."""
    console.rule("[bold]Root-Cause Analysis Report[/bold]")

    if not incidents:
        console.print("[green]No incidents to report.[/green]")
        return

    for incident in incidents:
        print_incident_detail(incident)

    # Summary table
    table = Table(
        title="Summary",
        show_header=True,
        header_style="bold cyan",
        box=None,
        padding=(0, 1),
    )
    table.add_column("ID")
    table.add_column("System")
    table.add_column("Status", justify="center")
    table.add_column("Action")
    table.add_column("Policy", justify="center")

    for inc in incidents:
        status_colour = _STATUS_COLOUR.get(inc.status, "white")
        inv = inc.investigation
        action = inv.proposed_action_id if inv else "—"
        allowed = (
            "[green]✓[/green]"
            if inc.policy_decision and inc.policy_decision.allowed
            else ("[red]✗[/red]" if inc.policy_decision else "—")
        )
        table.add_row(
            inc.id,
            inc.failure_event.system.value,
            f"[{status_colour}]{inc.status.value}[/{status_colour}]",
            action or "—",
            allowed,
        )

    console.print(table)
