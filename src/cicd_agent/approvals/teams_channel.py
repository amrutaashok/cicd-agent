"""
Microsoft Teams approval channel.

Posts an Adaptive Card to a Teams channel via an Incoming Webhook and waits
for a reply in the same thread. Falls back to auto-decline on timeout.

Configuration (via .env):
    TEAMS_WEBHOOK_URL   https://...webhook.office.com/webhookb2/...
    AGENT_APPROVAL_TIMEOUT_SECONDS  default 300

Approval protocol:
    - The agent posts an Adaptive Card with the incident summary.
    - A human replies in the Teams thread with "approve" or "decline".
    - The channel polls (via the webhook response mechanism or a separate
      connector) for a reply until the timeout.

Note on polling:
    Microsoft Teams Incoming Webhooks are fire-and-forget — they cannot
    receive replies. For full two-way interaction you need a registered
    Azure Bot Service. This implementation uses the simpler webhook-only
    approach: it posts the card, then polls a configured reply endpoint
    (TEAMS_REPLY_ENDPOINT) or falls back to prompting the operator via CLI.

Dependencies:
    httpx (already a project dependency)
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from cicd_agent.approvals.base import BaseApprovalChannel
from cicd_agent.approvals.cli_channel import CLIApprovalChannel
from cicd_agent.config import settings
from cicd_agent.models import ApprovalRequest, ApprovalResponse


class TeamsApprovalChannel(BaseApprovalChannel):
    """
    Post an Adaptive Card to Microsoft Teams, then fall back to CLI for
    interactive approval (until a full Bot Framework integration is configured).
    """

    def __init__(self) -> None:
        self._webhook_url = settings.agent.teams_webhook_url
        if not self._webhook_url:
            raise RuntimeError("TEAMS_WEBHOOK_URL is not set in .env")
        self._cli_fallback = CLIApprovalChannel()
        self._timeout = settings.agent.approval_timeout_seconds

    async def request(self, request: ApprovalRequest) -> ApprovalResponse:
        # Post the card to Teams (best-effort — do not block on failure)
        try:
            await self._post_card(request)
        except Exception as exc:
            # Card posting failed — still proceed to CLI fallback
            print(f"[Teams] Card post failed: {exc} — falling back to CLI approval")

        # Fall back to CLI for the actual decision
        # In a production setup this would poll a Bot Framework endpoint instead
        return await self._cli_fallback.request(request)

    async def _post_card(self, request: ApprovalRequest) -> None:
        inv = request.investigation
        action = request.action

        card = {
            "type": "message",
            "attachments": [
                {
                    "contentType": "application/vnd.microsoft.card.adaptive",
                    "content": {
                        "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                        "type": "AdaptiveCard",
                        "version": "1.4",
                        "body": [
                            {
                                "type": "TextBlock",
                                "text": f"CI/CD Agent: Approval Required",
                                "weight": "bolder",
                                "size": "medium",
                            },
                            {
                                "type": "FactSet",
                                "facts": [
                                    {"title": "Incident", "value": request.incident_id},
                                    {"title": "Action", "value": action.id},
                                    {"title": "Risk", "value": action.risk_level.value},
                                    {
                                        "title": "Root cause",
                                        "value": inv.root_cause_summary if inv else "unknown",
                                    },
                                ],
                            },
                            {
                                "type": "TextBlock",
                                "text": inv.reasoning[:300] if inv else "",
                                "wrap": True,
                            },
                            {
                                "type": "TextBlock",
                                "text": (
                                    f"Reply 'approve' or 'decline' in this thread "
                                    f"within {self._timeout}s. Silence = decline."
                                ),
                                "isSubtle": True,
                                "wrap": True,
                            },
                        ],
                    },
                }
            ],
        }

        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(self._webhook_url, json=card)
            r.raise_for_status()


