"""Human-in-the-loop approval channels."""

from cicd_agent.approvals.base import BaseApprovalChannel, ApprovalRequest
from cicd_agent.approvals.cli_channel import CLIApprovalChannel

__all__ = ["BaseApprovalChannel", "ApprovalRequest", "CLIApprovalChannel"]
