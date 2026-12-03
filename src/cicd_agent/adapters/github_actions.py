"""GitHub Actions adapter — detects failures and re-runs failed jobs."""

from __future__ import annotations

import time
from typing import Any

import httpx

from cicd_agent.adapters.base import BaseAdapter
from cicd_agent.config import settings
from cicd_agent.models import (
    ConnectivityResult,
    FailureEvent,
    FailureType,
    SystemName,
)
from cicd_agent.utils.log_sanitiser import sanitise_log


class GitHubActionsAdapter(BaseAdapter):
    system = SystemName.GITHUB_ACTIONS

    def __init__(self) -> None:
        cfg = settings.github
        if cfg is None:
            raise RuntimeError("GitHub config not set — check GITHUB_TOKEN, GITHUB_OWNER, GITHUB_REPO")
        self._cfg = cfg
        self._headers = {
            "Authorization": f"Bearer {cfg.token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self._base = cfg.base_url
        self._repo = f"{cfg.owner}/{cfg.repo}"

    # ── Connectivity ─────────────────────────────────────────────────────────

    async def check_connectivity(self) -> ConnectivityResult:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._base}/repos/{self._repo}",
                    headers=self._headers,
                )
                r.raise_for_status()
            latency_ms = (time.monotonic() - start) * 1000
            return ConnectivityResult(
                system=self.system, reachable=True, latency_ms=round(latency_ms, 1)
            )
        except Exception as exc:
            return ConnectivityResult(system=self.system, reachable=False, error=str(exc))

    # ── Detection ─────────────────────────────────────────────────────────────

    async def detect_failures(self) -> list[FailureEvent]:
        """Return workflow runs that completed with failure in the last 24 h."""
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                f"{self._base}/repos/{self._repo}/actions/runs",
                headers=self._headers,
                params={"status": "failure", "per_page": 10},
            )
            r.raise_for_status()

        events: list[FailureEvent] = []
        for run in r.json().get("workflow_runs", []):
            commit_sha = run.get("head_sha")
            commit_author = run.get("triggering_actor", {}).get("login")
            events.append(
                FailureEvent(
                    system=self.system,
                    failure_type=FailureType.GITHUB_ACTIONS_FAILURE,
                    external_id=str(run["id"]),
                    title=f"Workflow '{run['name']}' failed on {run['head_branch']}",
                    details={
                        "run_id": run["id"],
                        "run_number": run["run_number"],
                        "run_attempt": run["run_attempt"],
                        "workflow_name": run["name"],
                        "branch": run["head_branch"],
                        "conclusion": run["conclusion"],
                        "html_url": run["html_url"],
                    },
                    commit_sha=commit_sha,
                    commit_author=commit_author,
                )
            )
        return events

    # ── Investigation data ────────────────────────────────────────────────────

    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        run_id = event.details["run_id"]
        async with httpx.AsyncClient(timeout=30) as client:
            # Failed jobs
            jobs_r = await client.get(
                f"{self._base}/repos/{self._repo}/actions/runs/{run_id}/jobs",
                headers=self._headers,
            )
            jobs_r.raise_for_status()

            # Commit details
            commit_data: dict[str, Any] = {}
            if event.commit_sha:
                commit_r = await client.get(
                    f"{self._base}/repos/{self._repo}/commits/{event.commit_sha}",
                    headers=self._headers,
                )
                if commit_r.status_code == 200:
                    c = commit_r.json()
                    commit_data = {
                        "sha": c["sha"],
                        "message": c["commit"]["message"],
                        "author": c["commit"]["author"]["name"],
                        "files_changed": [f["filename"] for f in c.get("files", [])],
                    }

        failed_jobs = []
        max_bytes = settings.agent.log_max_bytes
        for job in jobs_r.json().get("jobs", []):
            if job["conclusion"] == "failure":
                # Fetch and sanitise logs for each failed step
                steps = [
                    {
                        "name": s["name"],
                        "conclusion": s["conclusion"],
                        "log": sanitise_log(
                            s.get("log", ""), max_bytes // max(len(jobs_r.json()["jobs"]), 1)
                        ),
                    }
                    for s in job.get("steps", [])
                    if s["conclusion"] == "failure"
                ]
                failed_jobs.append(
                    {
                        "job_name": job["name"],
                        "job_id": job["id"],
                        "steps": steps,
                        "html_url": job["html_url"],
                    }
                )

        return {
            "run_id": run_id,
            "run_attempt": event.details["run_attempt"],
            "workflow_name": event.details["workflow_name"],
            "branch": event.details["branch"],
            "failed_jobs": failed_jobs,
            "commit": commit_data,
        }

    # ── Execution ─────────────────────────────────────────────────────────────

    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        if action_id != "github_rerun_failed_jobs":
            return {"success": False, "error": f"Unknown action '{action_id}' for GitHub adapter"}

        run_id = params.get("run_id") or params.get("external_id")
        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"[DRY RUN] Would re-run failed jobs for run {run_id}",
            }

        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                f"{self._base}/repos/{self._repo}/actions/runs/{run_id}/rerun-failed-jobs",
                headers=self._headers,
            )
            if r.status_code in (201, 204):
                return {"success": True, "message": f"Re-run triggered for run {run_id}"}
            return {"success": False, "error": r.text, "status_code": r.status_code}

    # ── Validation ────────────────────────────────────────────────────────────

    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        """Poll for the latest run on the same branch; return healthy if it passed."""
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                f"{self._base}/repos/{self._repo}/actions/runs",
                headers=self._headers,
                params={"branch": event.details.get("branch"), "per_page": 5},
            )
            r.raise_for_status()

        runs = r.json().get("workflow_runs", [])
        if not runs:
            return {"healthy": False, "state": "no_runs_found"}

        latest = runs[0]
        conclusion = latest.get("conclusion")
        status = latest.get("status")

        return {
            "healthy": conclusion == "success",
            "state": conclusion or status,
            "run_id": latest["id"],
            "html_url": latest["html_url"],
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def get_run_attempt_count(self, run_id: int | str) -> int:
        """Return the current run_attempt number for a workflow run."""
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._base}/repos/{self._repo}/actions/runs/{run_id}",
                headers=self._headers,
            )
            r.raise_for_status()
        return r.json().get("run_attempt", 1)

    async def get_changed_files(self, commit_sha: str) -> list[str]:
        """Return file paths changed by a commit."""
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._base}/repos/{self._repo}/commits/{commit_sha}",
                headers=self._headers,
            )
            r.raise_for_status()
        return [f["filename"] for f in r.json().get("files", [])]

    async def create_issue(
        self, title: str, body: str, assignee: str | None = None, labels: list[str] | None = None
    ) -> dict[str, Any]:
        """Open a GitHub issue — used for escalation."""
        payload: dict[str, Any] = {"title": title, "body": body}
        if assignee:
            payload["assignees"] = [assignee]
        if labels:
            payload["labels"] = labels

        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.post(
                f"{self._base}/repos/{self._repo}/issues",
                headers=self._headers,
                json=payload,
            )
            r.raise_for_status()
        return r.json()
