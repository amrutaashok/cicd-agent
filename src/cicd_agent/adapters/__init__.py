"""CI/CD system adapters — one per external system."""

from cicd_agent.adapters.base import BaseAdapter
from cicd_agent.adapters.github_actions import GitHubActionsAdapter
from cicd_agent.adapters.jenkins import JenkinsAdapter
from cicd_agent.adapters.argocd import ArgoCDAdapter
from cicd_agent.adapters.airflow import AirflowAdapter

__all__ = [
    "BaseAdapter",
    "GitHubActionsAdapter",
    "JenkinsAdapter",
    "ArgoCDAdapter",
    "AirflowAdapter",
]
