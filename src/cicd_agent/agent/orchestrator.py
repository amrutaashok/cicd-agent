"""
Main orchestration loop.

Detect → Recall → Investigate → Propose → Policy guard →
Human approval (medium risk) → Execute → Validate (polling) → Learn or escalate

The AI model proposes; deterministic code decides.
If a fix does not validate, the loop escalates once the poll limit is reached.
"""

from __future__ import annotations

from typing import Any

from rich.console import Console

from cicd_agent.adapters.base import BaseAdapter
from cicd_agent.agent.investigator import Investigator
from cicd_agent.agent.validator import ValidationConfig, Validator
from cicd_agent.approvals.base import BaseApprovalChannel
from cicd_agent.guardrails.policy_guard import PolicyGuard
from cicd_agent.guardrails.runbook import RunbookLoader
from cicd_agent.memory.audit_trail import AuditTrail
from cicd_agent.memory.failure_memory import FailureMemory
from cicd_agent.models import (
    ApprovalMode,
    ExecutionResult,
    FailureEvent,
    Incident,
    IncidentStatus,
    SystemName,
    ValidationResult,
)
from cicd_agent.utils.id_generator import make_incident_id

console = Console()


class Orchestrator:
    def __init__(
        self,
        adapters: dict[str, BaseAdapter],
        investigator: Investigator,
        runbook: RunbookLoader,
        policy_guard: PolicyGuard,
        approval_channel: BaseApprovalChannel,
        memory: FailureMemory,
        audit: AuditTrail,
        execute: bool = False,
        validation_config: ValidationConfig | None = None,
    ) -> None:
        self._adapters = adapters
        self._investigator = investigator
        self._runbook = runbook
        self._guard = policy_guard
        self._approval = approval_channel
        self._memory = memory
        self._audit = audit
        self._execute = execute
        self._validation_config = validation_config or ValidationConfig.fast()

    async def run(self) -> list[Incident]:
        """Run one full detection and remediation cycle across all adapters."""
        all_incidents: list[Incident] = []

        events = await self._detect_all()

        if not events:
            console.print("[green]No failures detected.[/green]")
            return []

        console.print(f"[yellow]! Detected {len(events)} failure(s)[/yellow]")
        events = self._sort_by_dependency(events)

        for event in events:
            incident = await self._handle_event(event)
            all_incidents.append(incident)

        return all_incidents

    # ── Detection ─────────────────────────────────────────────────────────────

    async def _detect_all(self) -> list[FailureEvent]:
        events: list[FailureEvent] = []
        for name, adapter in self._adapters.items():
            try:
                found = await adapter.detect_failures()
                events.extend(found)
            except Exception as exc:
                console.print(f"[red]Detection error ({name}): {exc}[/red]")
        return events

    def _sort_by_dependency(self, events: list[FailureEvent]) -> list[FailureEvent]:
        """Root causes (Argo CD) before downstream (Jenkins, Airflow)."""
        priority = {
            SystemName.ARGOCD: 0,
            SystemName.GITHUB_ACTIONS: 1,
            SystemName.JENKINS: 2,
            SystemName.AIRFLOW: 3,
        }
        return sorted(events, key=lambda e: priority.get(e.system, 99))

    # ── Single incident lifecycle ──────────────────────────────────────────────

    async def _handle_event(self, event: FailureEvent) -> Incident:
        incident_id = make_incident_id(event.system.value, event.external_id)
        incident = Incident(id=incident_id, failure_event=event)

        console.rule(f"[bold]Incident {incident_id}[/bold]")
        console.print(f"  System : {event.system.value}")
        console.print(f"  Title  : {event.title}")

        # ── Skip if already handled ───────────────────────────────────────────
        if self._memory.has_handled(incident_id):
            console.print("[dim]  Already handled — skipping[/dim]")
            incident.status = IncidentStatus.SKIPPED
            self._audit.record_skip(incident_id, "Already handled in a previous run")
            return incident

        self._audit.record_detection(incident_id, event)

        # ── Recall prior fix for this failure signature ───────────────────────
        sig = FailureMemory.make_signature(
            event.system.value,
            event.failure_type.value,
            (
                event.details.get("workflow_name")
                or event.details.get("job_name")
                or event.details.get("dag_id")
                or event.external_id
            ),
        )
        prior = self._memory.recall(sig)
        if prior:
            console.print(
                f"  [cyan]Memory: last known fix for this signature "
                f"was '{prior['action_id']}' ({prior.get('success_count', 1)}x)[/cyan]"
            )

        # ── Investigate (read-only) ───────────────────────────────────────────
        incident.status = IncidentStatus.INVESTIGATING
        console.print("  [dim]Fetching investigation data...[/dim]")
        adapter = self._adapters.get(event.system.value)
        investigation_data: dict[str, Any] = {}
        if adapter:
            try:
                investigation_data = await adapter.fetch_investigation_data(event)
            except Exception as exc:
                console.print(f"  [red]Investigation data fetch failed: {exc}[/red]")

        console.print("  [dim]Calling AI model for root-cause analysis...[/dim]")
        investigation = await self._investigator.investigate(event, investigation_data, prior)
        incident.investigation = investigation
        self._audit.record_investigation(incident_id, investigation)

        console.print(f"  [bold]Root cause:[/bold] {investigation.root_cause_summary}")
        console.print(
            f"  [dim]Transient: {investigation.is_transient}  "
            f"Code defect: {investigation.is_code_defect}[/dim]"
        )
        if investigation.proposed_action_id:
            console.print(f"  [bold]Proposed action:[/bold] {investigation.proposed_action_id}")

        if not investigation.proposed_action_id:
            console.print("  [yellow]No action proposed — escalating[/yellow]")
            await self._escalate(incident, "No remediable action identified by the AI model")
            return incident

        # ── Policy guard ──────────────────────────────────────────────────────
        decision = await self._guard.evaluate(
            investigation,
            investigation.proposed_action_id,
            incident.attempts,
        )
        incident.policy_decision = decision
        self._audit.record_policy_decision(incident_id, decision)

        if not decision.allowed:
            console.print(f"  [red]Policy DENIED: {decision.denial_reason}[/red]")
            await self._escalate(incident, f"Policy denied: {decision.denial_reason}")
            return incident

        action = decision.action
        assert action is not None
        console.print(
            f"  [green]Policy ALLOWED: {action.id} "
            f"(risk={action.risk_level.value}, "
            f"approval={action.approval_mode.value})[/green]"
        )

        # ── Human approval (medium-risk actions) ──────────────────────────────
        if action.approval_mode == ApprovalMode.HUMAN:
            incident.status = IncidentStatus.AWAITING_APPROVAL
            self._audit.record_approval_request(incident_id, action.id, action.risk_level.value)
            console.print("  [bold yellow]Requesting human approval...[/bold yellow]")

            from cicd_agent.approvals.base import ApprovalRequest as AR
            request = AR(
                incident_id=incident_id,
                action=action,
                investigation=investigation,
            )
            response = await self._approval.request(request)
            incident.approval = response
            self._audit.record_approval_response(incident_id, response)

            if not response.approved:
                console.print(
                    f"  [red]Approval DECLINED by {response.approver}: "
                    f"{response.reason}[/red]"
                )
                await self._escalate(
                    incident,
                    f"Human declined the approval (approver={response.approver}): {response.reason}",
                )
                return incident

            console.print(f"  [green]Approved by {response.approver}[/green]")

        # ── Escalation actions hand off to a person; nothing is executed ──────
        if action.kind == "escalate":
            console.print("  [yellow]Escalating to the owner with the diagnosis[/yellow]")
            await self._escalate(
                incident,
                f"Routed to the owner by '{action.id}': {investigation.root_cause_summary}",
            )
            return incident

        # ── Execute ───────────────────────────────────────────────────────────
        incident.status = IncidentStatus.EXECUTING
        incident.attempts += 1

        # Build params: static runbook params < AI-proposed params < event details
        params: dict[str, Any] = {}
        params.update(action.parameters)
        params.update(investigation.proposed_action_params)
        params.update(event.details)

        dry_run = not self._execute

        if adapter:
            try:
                exec_result = await adapter.execute_action(action.id, params, dry_run=dry_run)
            except Exception as exc:
                exec_result = {
                    "success": False,
                    "error": f"execute_action raised an exception: {exc}",
                }
        else:
            exec_result = {
                "success": False,
                "error": f"No adapter registered for system '{event.system.value}'",
            }

        execution = ExecutionResult(
            action_id=action.id,
            success=exec_result.get("success", False),
            output=exec_result,
            error=exec_result.get("error"),
            dry_run=dry_run,
        )
        incident.execution = execution
        self._audit.record_execution(incident_id, execution)

        if dry_run:
            msg = exec_result.get("message", f"{action.id} would run on {event.system.value}")
            if not msg.startswith("[DRY RUN]"):
                msg = f"[DRY RUN] {msg}"
            console.print(f"  [dim]{msg}[/dim]")
            for step in action.follow_up:
                console.print(f"  [dim][DRY RUN] would run follow-up '{step}' after validation[/dim]")
            # A dry run changes nothing, including memory. Recording the incident as
            # handled would make a later --execute run skip it.
            incident.status = IncidentStatus.RESOLVED
            return incident

        if not execution.success:
            detail = execution.error or str(exec_result)
            console.print(f"  [red]Execution failed: {detail}[/red]")
            await self._escalate(incident, f"Execution of '{action.id}' failed: {detail}")
            return incident

        msg = exec_result.get("message", f"{action.id} executed")
        console.print(f"  [green]Executed: {msg}[/green]")

        # ── Validate (polling) ────────────────────────────────────────────────
        console.print(
            f"  [dim]Validating fix "
            f"(up to {self._validation_config.max_attempts} poll(s))...[/dim]"
        )

        if adapter:
            validator = Validator(adapter, self._validation_config)
            validation, poll_history = await validator.wait_for_green(event)
        else:
            validation = ValidationResult(
                validated=False,
                system=event.system,
                check_description="No adapter for validation",
                actual_state={"error": "no adapter"},
            )
            poll_history = []

        incident.validation = validation
        self._audit.record_validation(incident_id, validation)

        # Record each poll attempt for a complete audit trail
        for poll in poll_history:
            self._audit.record(
                "VALIDATION_POLL",
                incident_id,
                {
                    "attempt": poll.get("_poll_attempt"),
                    "healthy": poll.get("healthy"),
                    "state": poll.get("state"),
                },
            )

        if validation.validated:
            console.print(f"  [bold green]Fix validated — incident resolved[/bold green]")
            incident.status = IncidentStatus.RESOLVED
            self._memory.mark_handled(incident_id, "resolved", action.id)
            self._memory.learn(sig, action.id, notes=investigation.root_cause_summary)
            await self._run_follow_ups(incident, action)
        else:
            state_detail = validation.actual_state.get("state", validation.actual_state)
            console.print(
                f"  [red]Validation failed after {len(poll_history)} poll(s): "
                f"state={state_detail}[/red]"
            )
            await self._escalate(
                incident,
                f"Fix '{action.id}' did not validate after "
                f"{len(poll_history)} poll(s). Final state: {state_detail}",
            )

        return incident

    # ── Follow-ups ────────────────────────────────────────────────────────────

    async def _run_follow_ups(self, incident: Incident, action: Any) -> None:
        """Run the runbook's follow_up steps for a validated action."""
        for step in action.follow_up:
            if step == "revert_issue":
                await self._raise_revert_issue(incident, action)

    async def _raise_revert_issue(self, incident: Incident, action: Any) -> None:
        """Open an issue asking the owner to revert the commit behind a rolled-back deploy.

        The agent never reverts commits itself; that is out of scope.
        A failure here must not undo the resolved incident, so it is logged only.
        """
        event = incident.failure_event
        investigation = incident.investigation
        bad_revision = event.details.get("revision") or "unknown"

        body = "\n".join([
            f"The agent rolled back `{event.external_id}` with `{action.id}` and the "
            "rollback was validated against the live service.",
            "",
            f"**Incident**: {incident.id}",
            f"**Revision that was rolled back**: `{bad_revision}`",
            f"**Root cause**: {investigation.root_cause_summary if investigation else 'unknown'}",
            "",
            "**Requested action**: revert the commit that introduced this revision in "
            "source control, so the next sync does not redeploy it.",
            "",
            "The agent does not revert commits automatically.",
        ])

        github_adapter = self._adapters.get("github_actions")
        if github_adapter is None or not hasattr(github_adapter, "create_issue"):
            console.print("  [yellow]No GitHub adapter — revert issue not raised[/yellow]")
            self._audit.record(
                "FOLLOW_UP", incident.id,
                {"step": "revert_issue", "issue_url": "", "error": "no GitHub adapter"},
            )
            return

        try:
            issue = await github_adapter.create_issue(
                title=f"[CI/CD Agent] Revert commit for rolled-back deploy of {event.external_id}",
                body=body,
                assignee=event.commit_author,
                labels=["cicd-agent", "revert-requested"],
            )
            incident.follow_up_issue_url = issue.get("html_url", "")
            console.print(f"  [cyan]Revert follow-up issue: {incident.follow_up_issue_url}[/cyan]")
            self._audit.record(
                "FOLLOW_UP", incident.id,
                {"step": "revert_issue", "issue_url": incident.follow_up_issue_url},
            )
        except Exception as exc:
            console.print(f"  [red]Could not raise revert issue: {exc}[/red]")
            self._audit.record(
                "FOLLOW_UP", incident.id,
                {"step": "revert_issue", "issue_url": "", "error": str(exc)},
            )

    # ── Escalation ────────────────────────────────────────────────────────────

    async def _escalate(self, incident: Incident, reason: str) -> None:
        incident.status = IncidentStatus.ESCALATED
        event = incident.failure_event
        investigation = incident.investigation

        body_parts = [
            f"**Incident**: {incident.id}",
            f"**System**: {event.system.value}",
            f"**Failure**: {event.title}",
            "",
        ]

        if investigation:
            body_parts += [
                f"**Root cause**: {investigation.root_cause_summary}",
                "",
                f"**Reasoning**: {investigation.reasoning}",
                "",
                "**Evidence**:",
            ]
            for ev in investigation.evidence:
                body_parts.append(f"- {ev}")
            body_parts.append("")

        if incident.policy_decision and not incident.policy_decision.allowed:
            body_parts += [
                "**Precondition results**:",
                *[
                    f"- {r.get('type')}: {'PASS' if r.get('passed') else 'FAIL'} — {r.get('reason')}"
                    for r in incident.policy_decision.precondition_results
                ],
                "",
            ]

        body_parts.append(f"**Escalation reason**: {reason}")

        # Opening an issue is a change on GitHub, so a dry run only reports it.
        if not self._execute:
            console.print(
                f"  [dim][DRY RUN] would open issue '[CI/CD Agent] {event.title}' "
                f"assigned to {event.commit_author or 'nobody'}[/dim]"
            )
            self._audit.record_escalation(incident.id, "", f"[DRY RUN] {reason}")
            return

        # Open a GitHub issue (best-effort)
        github_adapter = self._adapters.get("github_actions")
        if github_adapter and hasattr(github_adapter, "create_issue"):
            try:
                issue = await github_adapter.create_issue(
                    title=f"[CI/CD Agent] {event.title}",
                    body="\n".join(body_parts),
                    assignee=event.commit_author,
                    labels=["cicd-agent", "needs-triage"],
                )
                incident.escalation_issue_url = issue.get("html_url", "")
                self._audit.record_escalation(incident.id, incident.escalation_issue_url, reason)
                console.print(f"  [cyan]Escalation issue: {incident.escalation_issue_url}[/cyan]")
            except Exception as exc:
                console.print(f"  [red]Failed to create escalation issue: {exc}[/red]")
                self._audit.record_escalation(
                    incident.id, "", f"Issue creation failed: {exc} — original reason: {reason}"
                )
        else:
            console.print("[yellow]  No GitHub adapter — escalation logged only[/yellow]")
            self._audit.record_escalation(incident.id, "", reason)

        self._memory.mark_handled(incident.id, "escalated", None)
