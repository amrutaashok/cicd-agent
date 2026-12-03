"""Argo CD adapter — detects bad deployments and triggers rollbacks."""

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


class ArgoCDAdapter(BaseAdapter):
    system = SystemName.ARGOCD

    def __init__(self) -> None:
        cfg = settings.argocd
        if cfg is None:
            raise RuntimeError("Argo CD config not set — check ARGOCD_URL, ARGOCD_TOKEN")
        self._cfg = cfg
        self._headers = {"Authorization": f"Bearer {cfg.token}"}
        self._verify = cfg.verify_ssl

    # ── Connectivity ─────────────────────────────────────────────────────────

    async def check_connectivity(self) -> ConnectivityResult:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10, verify=self._verify) as client:
                r = await client.get(
                    f"{self._cfg.url}/api/v1/applications/{self._cfg.app_name}",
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
        """Return failures: Degraded health or OutOfSync sync state."""
        async with httpx.AsyncClient(timeout=30, verify=self._verify) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{self._cfg.app_name}",
                headers=self._headers,
            )
            r.raise_for_status()

        app = r.json()
        health = app.get("status", {}).get("health", {})
        sync = app.get("status", {}).get("sync", {})
        health_status = health.get("status", "Unknown")
        sync_status = sync.get("status", "Unknown")

        events: list[FailureEvent] = []

        if health_status == "Degraded":
            events.append(
                FailureEvent(
                    system=self.system,
                    failure_type=FailureType.BAD_DEPLOYMENT,
                    external_id=self._cfg.app_name,
                    title=f"Argo CD app '{self._cfg.app_name}' is Degraded",
                    details={
                        "app_name": self._cfg.app_name,
                        "health_status": health_status,
                        "health_message": health.get("message", ""),
                        "sync_status": sync_status,
                        "revision": sync.get("revision", ""),
                    },
                )
            )
        elif sync_status == "OutOfSync":
            events.append(
                FailureEvent(
                    system=self.system,
                    failure_type=FailureType.ARGOCD_OUT_OF_SYNC,
                    external_id=self._cfg.app_name,
                    title=f"Argo CD app '{self._cfg.app_name}' is OutOfSync",
                    details={
                        "app_name": self._cfg.app_name,
                        "health_status": health_status,
                        "sync_status": sync_status,
                        "revision": sync.get("revision", ""),
                    },
                )
            )

        return events

    # ── Investigation data ────────────────────────────────────────────────────

    async def fetch_investigation_data(self, event: FailureEvent) -> dict[str, Any]:
        app_name = event.details["app_name"]
        async with httpx.AsyncClient(timeout=30, verify=self._verify) as client:
            # Application details
            app_r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{app_name}",
                headers=self._headers,
            )
            app_r.raise_for_status()

            # Deployment history (last 5)
            history_r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{app_name}/resource-tree",
                headers=self._headers,
            )

        app = app_r.json()
        history = app.get("status", {}).get("history", [])[-5:]

        return {
            "app_name": app_name,
            "health_status": app["status"]["health"]["status"],
            "sync_status": app["status"]["sync"]["status"],
            "current_revision": app["status"]["sync"].get("revision"),
            "deployment_history": history,
            "operation_state": app["status"].get("operationState", {}),
        }

    # ── Execution ─────────────────────────────────────────────────────────────

    async def execute_action(
        self, action_id: str, params: dict[str, Any], dry_run: bool = True
    ) -> dict[str, Any]:
        if action_id == "argocd_rollback":
            return await self._rollback(params, dry_run)
        if action_id == "argocd_sync":
            return await self._sync(params, dry_run)
        return {"success": False, "error": f"Unknown action '{action_id}' for Argo CD adapter"}

    async def _rollback(self, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        app_name = params.get("app_name", self._cfg.app_name)
        # Find the previous revision from history
        target_revision = await self._get_last_known_good_revision(app_name)
        if not target_revision:
            return {"success": False, "error": "No previous good revision found in history"}

        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"[DRY RUN] Would roll back '{app_name}' to revision {target_revision}",
            }

        async with httpx.AsyncClient(timeout=30, verify=self._verify) as client:
            r = await client.post(
                f"{self._cfg.url}/api/v1/applications/{app_name}/rollback",
                headers=self._headers,
                json={"id": target_revision},
            )
            if r.status_code == 200:
                return {
                    "success": True,
                    "message": f"Rollback to revision {target_revision} initiated for '{app_name}'",
                }
            return {"success": False, "error": r.text, "status_code": r.status_code}

    async def _sync(self, params: dict[str, Any], dry_run: bool) -> dict[str, Any]:
        app_name = params.get("app_name", self._cfg.app_name)
        if dry_run:
            return {
                "success": True,
                "dry_run": True,
                "message": f"[DRY RUN] Would sync Argo CD app '{app_name}'",
            }

        async with httpx.AsyncClient(timeout=30, verify=self._verify) as client:
            r = await client.post(
                f"{self._cfg.url}/api/v1/applications/{app_name}/sync",
                headers=self._headers,
                json={},
            )
            if r.status_code == 200:
                return {"success": True, "message": f"Sync triggered for '{app_name}'"}
            return {"success": False, "error": r.text, "status_code": r.status_code}

    # ── Validation ────────────────────────────────────────────────────────────

    async def validate_fix(self, event: FailureEvent) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10, verify=self._verify) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{self._cfg.app_name}",
                headers=self._headers,
            )
            r.raise_for_status()

        app = r.json()
        health_status = app["status"]["health"]["status"]
        sync_status = app["status"]["sync"]["status"]

        return {
            "healthy": health_status == "Healthy" and sync_status == "Synced",
            "state": f"health={health_status} sync={sync_status}",
            "health_status": health_status,
            "sync_status": sync_status,
        }

    # ── Helpers ───────────────────────────────────────────────────────────────

    async def get_deployment_history(self, app_name: str | None = None) -> list[dict[str, Any]]:
        """Return the full deployment history for the application."""
        name = app_name or self._cfg.app_name
        async with httpx.AsyncClient(timeout=10, verify=self._verify) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{name}",
                headers=self._headers,
            )
            r.raise_for_status()
        return r.json().get("status", {}).get("history", [])

    async def _get_last_known_good_revision(self, app_name: str) -> int | None:
        """Return the history ID of the second-most-recent deployment (the one before current)."""
        history = await self.get_deployment_history(app_name)
        if len(history) < 2:
            return None
        # history is ordered oldest→newest; second to last is "last known good"
        return history[-2].get("id")

    async def get_app_health(self) -> str:
        """Return just the health status string."""
        async with httpx.AsyncClient(timeout=10, verify=self._verify) as client:
            r = await client.get(
                f"{self._cfg.url}/api/v1/applications/{self._cfg.app_name}",
                headers=self._headers,
            )
            r.raise_for_status()
        return r.json()["status"]["health"]["status"]
