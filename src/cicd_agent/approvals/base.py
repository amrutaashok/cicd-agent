"""Abstract base class for approval channels."""

from __future__ import annotations

from abc import ABC, abstractmethod

from cicd_agent.models import ApprovalRequest, ApprovalResponse

# Re-export so other modules import from here
__all__ = ["BaseApprovalChannel", "ApprovalRequest", "ApprovalResponse"]


class BaseApprovalChannel(ABC):
    @abstractmethod
    async def request(self, request: ApprovalRequest) -> ApprovalResponse:
        """
        Present an approval request and return the human's decision.

        Unattended runs (no interactive terminal, timeout exceeded) MUST return
        ApprovalResponse(approved=False) — never default to yes.
        """
        ...
