"""
Factory that builds the adapter registry from whatever env vars are configured.

Adapters whose required env vars are absent are silently omitted so the agent
works even when only a subset of systems is configured.
"""

from __future__ import annotations

from cicd_agent.config import settings


def build_adapters() -> dict:
    """Return a dict of {system_name: adapter_instance} for all configured systems."""
    adapters: dict = {}

    if settings.github:
        from cicd_agent.adapters.github_actions import GitHubActionsAdapter
        adapters["github_actions"] = GitHubActionsAdapter()

    if settings.jenkins:
        from cicd_agent.adapters.jenkins import JenkinsAdapter
        adapters["jenkins"] = JenkinsAdapter()

    if settings.argocd:
        from cicd_agent.adapters.argocd import ArgoCDAdapter
        adapters["argocd"] = ArgoCDAdapter()

    if settings.airflow:
        from cicd_agent.adapters.airflow import AirflowAdapter
        adapters["airflow"] = AirflowAdapter()

    # Traffic API is always included for health precondition checks
    from cicd_agent.adapters.traffic_api import TrafficAPIAdapter
    adapters["traffic_api"] = TrafficAPIAdapter()

    return adapters
