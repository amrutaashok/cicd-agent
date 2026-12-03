"""Interactive CLI approval channel — prompts the operator at the terminal."""

from __future__ import annotations

import sys

import anyio
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from cicd_agent.approvals.base import BaseApprovalChannel
from cicd_agent.config import settings
from cicd_agent.models import ApprovalRequest, ApprovalResponse

console = Console()


class CLIApprovalChannel(BaseApprovalChannel):
    async def request(self, request: ApprovalRequest) -> ApprovalResponse:
        self._display_request(request)

        # Non-interactive environment (CI, no TTY) — default to "no"
        if not sys.stdin.isatty():
            console.print(
                "[yellow]Non-interactive environment — defaulting to DECLINE (safe default)[/yellow]"
            )
            return ApprovalResponse(
                approved=False,
                approver="system",
                reason="Non-interactive environment; unattended runs default to no",
            )

        timeout = settings.agent.approval_timeout_seconds
        console.print(
            f"\n[bold]Approve this action? (y/N) — timeout {timeout}s:[/bold] ",
            end="",
        )

        try:
            # readline blocks, so run it in a worker thread and enforce the timeout
            # here. This works on Windows, where select() on stdin does not.
            with anyio.fail_after(timeout):
                answer = await anyio.to_thread.run_sync(
                    sys.stdin.readline, abandon_on_cancel=True
                )
        except TimeoutError:
            console.print("\n[yellow]Timeout — defaulting to DECLINE[/yellow]")
            return ApprovalResponse(
                approved=False,
                approver="system",
                reason=f"No response within {timeout}s timeout",
            )

        approved = answer.strip().lower() in ("y", "yes")
        return ApprovalResponse(
            approved=approved,
            approver="operator",
            reason="Operator approved via CLI" if approved else "Operator declined via CLI",
        )

    def _display_request(self, request: ApprovalRequest) -> None:
        inv = request.investigation

        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_row("[bold]Incident[/bold]", request.incident_id)
        table.add_row("[bold]Action[/bold]", request.action.id)
        table.add_row("[bold]Risk[/bold]", f"[red]{request.action.risk_level.value}[/red]")
        table.add_row("[bold]Root cause[/bold]", inv.root_cause_summary)
        table.add_row("[bold]Reasoning[/bold]", inv.reasoning[:300])

        console.print(
            Panel(table, title="[bold yellow]⚠ APPROVAL REQUIRED[/bold yellow]", border_style="yellow")
        )

