"""Apache Airflow adapter — detects failed tasks and clears them for retry."""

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


class AirflowAdapter(BaseAdapter):
    system = SystemName.AIRFLOW

    def __init__(self) -> None:
        cfg = settings.airflow
        if cfg is None:
            raise RuntimeError("Airflow config not set — check AIRFLOW_URL")
        self._cfg = cfg
        self._auth = (cfg.user, cfg.password)

    # ── Connectivity ─────────────────────────────────────────────────────────

    async def check_connectivity(self) -> ConnectivityResult:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._cfg.url}/api/v1/health",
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
        """Return failed or upstream_failed task instances from recent DAG runs."""
        dag_id = self._cfg.dag_id
        async with httpx.AsyncClient(timeout=30) as client:
            # Get recent DAG runs
            runs_r = await client.get(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns",
                auth=self._auth,
                params={"limit": 5, "order_by": "-execution_date"},
            )
            runs_r.raise_for_status()

        events: list[FailureEvent] = []
        for run in runs_r.json().get("dag_runs", []):
            if run["state"] not in ("failed",):
                continue

            run_id = run["dag_run_id"]
            async with httpx.AsyncClient(timeout=30) as client:
                tasks_r = await client.get(
                    f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances",
                    auth=self._auth,
                )
                tasks_r.raise_for_status()

            for task in tasks_r.json().get("task_instances", []):
                if task["state"] in ("failed", "upstream_failed"):
                    events.append(
                        FailureEvent(
                            system=self.system,
                            failure_type=FailureType.AIRFLOW_TASK_FAILURE,
                            external_id=f"{dag_id}/{run_id}/{task['task_id']}",
                            title=f"Airflow task '{task['task_id']}' in run '{run_id}' {task['state']}",
                            details={
                                "dag_id": dag_id,
                                "run_id": run_id,
                                "task_id": task["task_id"],
                                "state": task["state"],
                                "execution_date": task["execution_date"],
                                "try_number": task.get("try_number", 1),
                            },
                        )
                    )
        return events

    # ── Investigation data ────────────────────────────────────────────────────

    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        dag_id = event.details["dag_id"]
        run_id = event.details["run_id"]
        task_id = event.details["task_id"]
        try_number = event.details.get("try_number", 1)

        async with httpx.AsyncClient(timeout=30) as client:
            # Task instance details
            task_r = await client.get(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}",
                auth=self._auth,
            )

            # Task logs
            log_r = await client.get(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}/logs/{try_number}",
                auth=self._auth,
            )

        task_data = task_r.json() if task_r.status_code == 200 else {}
        raw_log = log_r.text if log_r.status_code == 200 else ""

        return {
            "dag_id": dag_id,
            "run_id": run_id,
            "task_id": task_id,
            "state": task_data.get("state"),
            "start_date": task_data.get("start_date"),
            "end_date": task_data.get("end_date"),
            "duration": task_data.get("duration"),
            "try_number": try_number,
            "log": sanitise_log(raw_log, settings.agent.log_max_bytes),
        }

    # ── Execution ─────────────────────────────────────────────────────────────

    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        if action_id != "airflow_clear_task":
            return {"success": False, "error": f"Unknown action '{action_id}' for Airflow adapter"}

        dag_id = params.get("dag_id", self._cfg.dag_id)
        run_id = params.get("run_id")
        task_id = params.get("task_id")

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"[DRY RUN] Would clear task '{task_id}' in run '{run_id}' of DAG '{dag_id}'",
            }

        # Clearing a task via the Airflow REST API: PATCH task instance state to None
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.patch(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}",
                auth=self._auth,
                json={"dry_run": False, "new_state": "failed"},  # first mark failed
            )
            # Then use the clear endpoint
            clear_r = await client.post(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/clearTaskInstances",
                auth=self._auth,
                json={
                    "dry_run": False,
                    "task_ids": [task_id],
                    "dag_run_id": run_id,
                    "include_downstream": False,
                    "include_upstream": False,
                    "include_future": False,
                    "include_past": False,
                    "only_failed": True,
                },
            )

        if clear_r.status_code == 200:
            return {
                "success": True,
                "message": f"Task '{task_id}' cleared in run '{run_id}', will retry on next scheduler cycle",
            }
        return {"success": False, "error": clear_r.text, "status_code": clear_r.status_code}

    # ── Validation ────────────────────────────────────────────────────────────

    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        dag_id = event.details["dag_id"]
        run_id = event.details["run_id"]
        task_id = event.details["task_id"]

        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}",
                auth=self._auth,
            )
            r.raise_for_status()

        task = r.json()
        state = task.get("state", "unknown")
        return {
            "healthy": state == "success",
            "state": state,
            "task_id": task_id,
            "run_id": run_id,
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def get_task_state(self, dag_id: str, run_id: str, task_id: str) -> str:
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/dags/{dag_id}/dagRuns/{run_id}/taskInstances/{task_id}",
                auth=self._auth,
            )
            if r.status_code == 404:
                return "not_found"
            r.raise_for_status()
        return r.json().get("state", "unknown")
