"""
Slack approval channel.

Posts a rich approval request to a Slack channel and waits for a reaction or
slash-command response. Falls back to auto-decline if no response arrives within
the configured timeout.

Configuration (via .env):
    SLACK_BOT_TOKEN      xoxb-... bot token with chat:write and reactions:read
    SLACK_APPROVAL_CHANNEL   #cicd-approvals (channel name or ID)
    AGENT_APPROVAL_TIMEOUT_SECONDS  default 300

Message format:
    The bot posts a Block Kit message with an approve / decline button.
    It then polls for a button-click response every 5 seconds until timeout.

Approval protocol:
    - Approve:  user clicks the "Approve" button (or replies with "approve")
    - Decline:  user clicks the "Decline" button (or replies with "decline")
    - Timeout:  treated as decline (safe default)

Dependencies:
    pip install slack-sdk
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from cicd_agent.approvals.base import BaseApprovalChannel
from cicd_agent.config import settings
from cicd_agent.models import ApprovalRequest, ApprovalResponse


class SlackApprovalChannel(BaseApprovalChannel):
    """Send an approval request to Slack and wait for a human response."""

    def __init__(self) -> None:
        try:
            from slack_sdk import WebClient
        except ImportError:
            raise RuntimeError(
                "slack-sdk is not installed. Run: pip install slack-sdk"
            )
        token = settings.agent.slack_bot_token
        if not token:
            raise RuntimeError("SLACK_BOT_TOKEN is not set in .env")
        self._client = WebClient(token=token)
        self._channel = settings.agent.slack_approval_channel or "#cicd-approvals"
        self._timeout = settings.agent.approval_timeout_seconds

    async def request(self, request: ApprovalRequest) -> ApprovalResponse:
        inv = request.investigation
        action = request.action

        blocks = self._build_blocks(request)

        # Post the message (sync SDK, run in thread)
        import anyio
        result = await anyio.to_thread.run_sync(
            lambda: self._client.chat_postMessage(
                channel=self._channel,
                text=(
                    f"[CI/CD Agent] Approval required for `{action.id}` "
                    f"on incident `{request.incident_id}`"
                ),
                blocks=blocks,
            )
        )

        ts = result["ts"]
        channel_id = result["channel"]

        # Poll for a button-action callback stored in a pinned message / reaction
        # For simplicity this polls the channel for a reply containing approve/decline
        approved, approver, reason = await self._wait_for_response(
            channel_id, ts, self._timeout
        )

        return ApprovalResponse(
            approved=approved,
            approver=approver or "slack-user",
            reason=reason,
        )

    def _build_blocks(self, request: ApprovalRequest) -> list[dict[str, Any]]:
        inv = request.investigation
        action = request.action
        return [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f":warning: Approval Required — {action.id}",
                },
            },
            {
                "type": "section",
                "fields": [
                    {"type": "mrkdwn", "text": f"*Incident*\n`{request.incident_id}`"},
                    {"type": "mrkdwn", "text": f"*Action*\n`{action.id}`"},
                    {"type": "mrkdwn", "text": f"*Risk*\n{action.risk_level.value}"},
                    {
                        "type": "mrkdwn",
                        "text": f"*Root cause*\n{inv.root_cause_summary if inv else 'unknown'}",
                    },
                ],
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f"*Reasoning*\n{inv.reasoning[:500] if inv else '—'}"
                    ),
                },
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": (
                        f":clock1: Reply with `approve` or `decline` within "
                        f"{self._timeout}s. Silence = decline."
                    ),
                },
            },
        ]

    async def _wait_for_response(
        self, channel_id: str, thread_ts: str, timeout: int
    ) -> tuple[bool, str | None, str]:
        """
        Poll the thread for a reply containing 'approve' or 'decline'.
        Returns (approved, approver_id, reason).
        """
        import anyio
        deadline = time.monotonic() + timeout
        poll_interval = 5.0

        while time.monotonic() < deadline:
            await asyncio.sleep(poll_interval)
            try:
                replies = await anyio.to_thread.run_sync(
                    lambda: self._client.conversations_replies(
                        channel=channel_id, ts=thread_ts
                    )
                )
                messages = replies.get("messages", [])
                # Skip the first message (the original bot post)
                for msg in messages[1:]:
                    text = msg.get("text", "").lower().strip()
                    user = msg.get("user", "unknown-slack-user")
                    if "approve" in text:
                        return True, user, f"Approved via Slack by {user}"
                    if "decline" in text or "reject" in text or "no" == text:
                        return False, user, f"Declined via Slack by {user}"
            except Exception:
                pass  # network blip — keep polling

        return False, None, f"No response within {timeout}s timeout — defaulting to decline"
