"""Jenkins adapter — detects failed builds and triggers rebuilds."""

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


class JenkinsAdapter(BaseAdapter):
    system = SystemName.JENKINS

    def __init__(self) -> None:
        cfg = settings.jenkins
        if cfg is None:
            raise RuntimeError("Jenkins config not set — check JENKINS_URL, JENKINS_USER, JENKINS_TOKEN")
        self._cfg = cfg
        self._auth = (cfg.user, cfg.token)

    # ── Connectivity ─────────────────────────────────────────────────────────

    async def check_connectivity(self) -> ConnectivityResult:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._cfg.url}/api/json",
                    auth=self._auth,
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
        """Return all jobs with their last build in FAILURE or UNSTABLE state."""
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.get(
                f"{self._cfg.url}/api/json",
                auth=self._auth,
                params={"tree": "jobs[name,url,lastBuild[number,result,url,timestamp]]"},
            )
            r.raise_for_status()

        events: list[FailureEvent] = []
        for job in r.json().get("jobs", []):
            last = job.get("lastBuild")
            if last and last.get("result") in ("FAILURE", "UNSTABLE"):
                events.append(
                    FailureEvent(
                        system=self.system,
                        failure_type=FailureType.JENKINS_FAILURE,
                        external_id=f"{job['name']}#{last['number']}",
                        title=f"Jenkins job '{job['name']}' build #{last['number']} {last['result']}",
                        details={
                            "job_name": job["name"],
                            "job_url": job["url"],
                            "build_number": last["number"],
                            "result": last["result"],
                            "build_url": last["url"],
                            "timestamp": last.get("timestamp"),
                        },
                    )
                )
        return events

    # ── Investigation data ────────────────────────────────────────────────────

    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        job_name = event.details["job_name"]
        build_number = event.details["build_number"]

        async with httpx.AsyncClient(timeout=30) as client:
            # Build details
            build_r = await client.get(
                f"{self._cfg.url}/job/{job_name}/{build_number}/api/json",
                auth=self._auth,
                params={"tree": "result,duration,actions,changeSet,culprits,description"},
            )
            build_r.raise_for_status()

            # Console log (trimmed)
            log_r = await client.get(
                f"{self._cfg.url}/job/{job_name}/{build_number}/consoleText",
                auth=self._auth,
            )

        build = build_r.json()
        raw_log = log_r.text if log_r.status_code == 200 else ""

        return {
            "job_name": job_name,
            "build_number": build_number,
            "result": build.get("result"),
            "duration_ms": build.get("duration"),
            "culprits": build.get("culprits", []),
            "change_set": build.get("changeSet", {}),
            "console_log": sanitise_log(raw_log, settings.agent.log_max_bytes),
        }

    # ── Execution ─────────────────────────────────────────────────────────────

    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        if action_id != "jenkins_rebuild":
            return {"success": False, "error": f"Unknown action '{action_id}' for Jenkins adapter"}

        job_name = params.get("job_name")
        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"[DRY RUN] Would trigger new build for Jenkins job '{job_name}'",
            }

        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(
                f"{self._cfg.url}/job/{job_name}/build",
                auth=self._auth,
            )
            if r.status_code in (200, 201):
                location = r.headers.get("Location", "")
                return {"success": True, "queue_url": location, "message": f"Build triggered for '{job_name}'"}
            return {"success": False, "error": r.text, "status_code": r.status_code}

    # ── Validation ────────────────────────────────────────────────────────────

    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        job_name = event.details["job_name"]
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._cfg.url}/job/{job_name}/lastBuild/api/json",
                auth=self._auth,
                params={"tree": "number,result,building"},
            )
            r.raise_for_status()

        build = r.json()
        result = build.get("result")
        building = build.get("building", False)

        return {
            "healthy": result == "SUCCESS",
            "state": "building" if building else (result or "unknown"),
            "build_number": build.get("number"),
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def get_build_attempt_count(self, job_name: str) -> int:
        """Return the total number of builds for this job (proxy for attempt count)."""
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._cfg.url}/job/{job_name}/api/json",
                auth=self._auth,
                params={"tree": "nextBuildNumber"},
            )
            r.raise_for_status()
        return r.json().get("nextBuildNumber", 1) - 1

    async def get_job_state(self, job_name: str) -> str:
        """Return the result of the last build for a job."""
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._cfg.url}/job/{job_name}/lastBuild/api/json",
                auth=self._auth,
                params={"tree": "result,building"},
            )
            if r.status_code == 404:
                return "NO_BUILD"
            r.raise_for_status()
        b = r.json()
        if b.get("building"):
            return "BUILDING"
        return b.get("result", "UNKNOWN")
