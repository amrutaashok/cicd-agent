"""
Traffic API health adapter — monitors the live traffic-api service.

This adapter is used for precondition checks (is the service healthy/unhealthy?)
and post-rollback validation. It does not detect CI/CD failures directly.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from cicd_agent.config import settings
from cicd_agent.models import ConnectivityResult, FailureEvent, SystemName


class TrafficAPIAdapter:
    """Lightweight health checker — not a full BaseAdapter (no failure detection)."""

    system = SystemName.TRAFFIC_API

    def __init__(self) -> None:
        self._cfg = settings.traffic_api

    async def check_connectivity(self) -> ConnectivityResult:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(
                    f"{self._cfg.url}{self._cfg.health_path}",
                )
                r.raise_for_status()
            latency_ms = (time.monotonic() - start) * 1000
            return ConnectivityResult(
                system=self.system, reachable=True, latency_ms=round(latency_ms, 1)
            )
        except Exception as exc:
            return ConnectivityResult(system=self.system, reachable=False, error=str(exc))

    async def check_health(self) -> dict[str, Any]:
        """
        Return detailed health including error rate and latency.

        Returns {"healthy": bool, "error_rate": float, "p95_latency_ms": float, ...}
        """
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                r = await client.get(f"{self._cfg.url}{self._cfg.health_path}")

            if r.status_code >= 500:
                return {
                    "healthy": False,
                    "reason": f"HTTP {r.status_code}",
                    "status_code": r.status_code,
                }

            data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            error_rate = float(data.get("error_rate_pct", 0.0))
            p95_latency = float(data.get("p95_latency_ms", 0.0))

            healthy = (
                r.status_code < 400
                and error_rate < self._cfg.error_rate_threshold
                and (p95_latency == 0 or p95_latency < self._cfg.latency_threshold_ms)
            )

            return {
                "healthy": healthy,
                "status_code": r.status_code,
                "error_rate_pct": error_rate,
                "p95_latency_ms": p95_latency,
                "error_rate_threshold": self._cfg.error_rate_threshold,
                "latency_threshold_ms": self._cfg.latency_threshold_ms,
            }

        except Exception as exc:
            return {"healthy": False, "reason": str(exc)}

    # Stubs so the policy guard can call check_connectivity and check_health uniformly
    async def detect_failures(self) -> list[FailureEvent]:
        return []

    async def execute_action(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return {"success": False, "error": "TrafficAPIAdapter does not support execute_action"}

    async def validate_fix(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await self.check_health()

    async def fetch_investigation_data(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        return await self.check_health()
