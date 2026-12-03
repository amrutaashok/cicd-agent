"""Builds the approval channel selected by APPROVAL_CHANNEL (cli | slack | teams)."""

from __future__ import annotations

from cicd_agent.approvals.base import BaseApprovalChannel
from cicd_agent.config import settings


def build_approval_channel() -> BaseApprovalChannel:
    """Return the configured approval channel. Defaults to the interactive CLI."""
    channel = settings.agent.approval_channel.lower()

    if channel == "slack":
        from cicd_agent.approvals.slack_channel import SlackApprovalChannel
        return SlackApprovalChannel()
    if channel == "teams":
        from cicd_agent.approvals.teams_channel import TeamsApprovalChannel
        return TeamsApprovalChannel()
    if channel == "cli":
        from cicd_agent.approvals.cli_channel import CLIApprovalChannel
        return CLIApprovalChannel()

    raise ValueError(
        f"Unknown APPROVAL_CHANNEL '{channel}'. Use one of: cli, slack, teams."
    )
