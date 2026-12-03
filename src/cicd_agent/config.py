"""Centralised configuration loaded from environment variables / .env file."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings

# Load .env from project root (two levels up from this file inside src/)
_ENV_PATH = Path(__file__).parent.parent.parent / ".env"
load_dotenv(_ENV_PATH, override=False)


class ModelConfig(BaseSettings):
    provider: str = Field("anthropic", alias="MODEL_PROVIDER")
    name: str = Field("claude-3-5-sonnet-20241022", alias="MODEL_NAME")

    # Anthropic
    anthropic_api_key: str | None = Field(None, alias="ANTHROPIC_API_KEY")

    # OpenAI
    openai_api_key: str | None = Field(None, alias="OPENAI_API_KEY")

    # Azure OpenAI
    azure_openai_api_key: str | None = Field(None, alias="AZURE_OPENAI_API_KEY")
    azure_openai_endpoint: str | None = Field(None, alias="AZURE_OPENAI_ENDPOINT")
    azure_openai_deployment: str | None = Field(None, alias="AZURE_OPENAI_DEPLOYMENT")

    model_config = {"populate_by_name": True, "extra": "ignore"}

    @field_validator("provider")
    @classmethod
    def validate_provider(cls, v: str) -> str:
        allowed = {"anthropic", "openai", "azure"}
        if v not in allowed:
            raise ValueError(f"MODEL_PROVIDER must be one of {allowed}, got '{v}'")
        return v


class GitHubConfig(BaseSettings):
    token: str = Field(..., alias="GITHUB_TOKEN")
    owner: str = Field(..., alias="GITHUB_OWNER")
    repo: str = Field(..., alias="GITHUB_REPO")
    base_url: str = Field("https://api.github.com", alias="GITHUB_API_URL")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class JenkinsConfig(BaseSettings):
    url: str = Field("http://localhost:8080", alias="JENKINS_URL")
    user: str = Field(..., alias="JENKINS_USER")
    token: str = Field(..., alias="JENKINS_TOKEN")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class ArgoCDConfig(BaseSettings):
    url: str = Field("https://localhost:8443", alias="ARGOCD_URL")
    token: str = Field(..., alias="ARGOCD_TOKEN")
    app_name: str = Field("traffic-api", alias="ARGOCD_APP_NAME")
    verify_ssl: bool = Field(False, alias="ARGOCD_VERIFY_SSL")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class AirflowConfig(BaseSettings):
    url: str = Field("http://localhost:8081", alias="AIRFLOW_URL")
    user: str = Field("admin", alias="AIRFLOW_USER")
    password: str = Field("admin", alias="AIRFLOW_PASSWORD")
    dag_id: str = Field("traffic_probe_pipeline", alias="AIRFLOW_DAG_ID")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class TrafficAPIConfig(BaseSettings):
    url: str = Field("http://localhost:8000", alias="TRAFFIC_API_URL")
    health_path: str = Field("/health", alias="TRAFFIC_API_HEALTH_PATH")
    error_rate_threshold: float = Field(5.0, alias="TRAFFIC_API_ERROR_RATE_THRESHOLD")
    latency_threshold_ms: float = Field(500.0, alias="TRAFFIC_API_LATENCY_THRESHOLD_MS")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class AgentConfig(BaseSettings):
    execute: bool = Field(False, alias="AGENT_EXECUTE")
    log_max_bytes: int = Field(8192, alias="AGENT_LOG_MAX_BYTES")
    approval_timeout_seconds: int = Field(300, alias="AGENT_APPROVAL_TIMEOUT_SECONDS")
    approval_channel: str = Field("cli", alias="APPROVAL_CHANNEL")

    # Slack
    slack_bot_token: str | None = Field(None, alias="SLACK_BOT_TOKEN")
    slack_approval_channel: str | None = Field(None, alias="SLACK_APPROVAL_CHANNEL")

    # Teams
    teams_webhook_url: str | None = Field(None, alias="TEAMS_WEBHOOK_URL")

    # Paths
    audit_dir: Path = Field(Path("audit"), alias="AUDIT_DIR")
    memory_file: Path = Field(Path("memory/failure_memory.json"), alias="MEMORY_FILE")
    runbook_path: Path = Field(Path("runbook.yaml"), alias="RUNBOOK_PATH")

    model_config = {"populate_by_name": True, "extra": "ignore"}


class Settings(BaseSettings):
    """Aggregate settings object. Instantiate once at startup."""

    model: ModelConfig = Field(default_factory=ModelConfig)
    github: GitHubConfig | None = None
    jenkins: JenkinsConfig | None = None
    argocd: ArgoCDConfig | None = None
    airflow: AirflowConfig | None = None
    traffic_api: TrafficAPIConfig = Field(default_factory=TrafficAPIConfig)
    agent: AgentConfig = Field(default_factory=AgentConfig)

    model_config = {"populate_by_name": True, "extra": "ignore"}

    @classmethod
    def load(cls) -> "Settings":
        """Load settings, initialising only the adapters whose env vars are present."""
        import os

        settings = cls()

        # Conditionally build adapter configs so missing vars don't crash startup
        if os.getenv("GITHUB_TOKEN"):
            settings.github = GitHubConfig()
        if os.getenv("JENKINS_TOKEN"):
            settings.jenkins = JenkinsConfig()
        if os.getenv("ARGOCD_TOKEN"):
            settings.argocd = ArgoCDConfig()
        if os.getenv("AIRFLOW_URL"):
            settings.airflow = AirflowConfig()

        return settings


# Module-level singleton — imported by all other modules
settings = Settings.load()
