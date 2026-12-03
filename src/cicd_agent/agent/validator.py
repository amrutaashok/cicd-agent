"""
Post-action validator — polls the system after execution until the fix is confirmed.

Design
------
After an action is executed the validator polls the relevant adapter's
validate_fix() method on a configurable backoff schedule. Only a confirmed
green state counts as resolved; anything else after the attempt limit is reached
causes the incident to escalate.

This is decoupled from the orchestrator so it can be tested independently and
reused by any future execution path.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from cicd_agent.models import FailureEvent, SystemName, ValidationResult


@dataclass
class ValidationConfig:
    """Controls how the validator polls for a fix confirmation."""

    # Total number of poll attempts before giving up
    max_attempts: int = 5
    # Seconds between each poll (increases linearly: 1x, 2x, 3x … base_interval_s)
    base_interval_s: float = 10.0
    # Cap on the interval between retries
    max_interval_s: float = 60.0

    @classmethod
    def fast(cls) -> "ValidationConfig":
        """Short waits for tests and demos."""
        return cls(max_attempts=3, base_interval_s=1.0, max_interval_s=5.0)

    @classmethod
    def production(cls) -> "ValidationConfig":
        """Realistic waits for live systems."""
        return cls(max_attempts=6, base_interval_s=15.0, max_interval_s=90.0)


class Validator:
    """Polls an adapter's validate_fix() until the system reports healthy."""

    def __init__(self, adapter: Any, config: ValidationConfig | None = None) -> None:
        self._adapter = adapter
        self._config = config or ValidationConfig()

    async def wait_for_green(
        self, event: FailureEvent
    ) -> tuple[ValidationResult, list[dict[str, Any]]]:
        """
        Poll until healthy or max_attempts is reached.

        Returns:
            (ValidationResult, poll_history)
            ValidationResult.validated is True only if the system confirmed healthy.
            poll_history is a list of raw results from each poll, for the audit trail.
        """
        config = self._config
        poll_history: list[dict[str, Any]] = []

        for attempt in range(1, config.max_attempts + 1):
            raw = await self._adapter.validate_fix(event)
            raw["_poll_attempt"] = attempt
            poll_history.append(raw)

            is_healthy = raw.get("healthy", False)

            if is_healthy:
                return (
                    ValidationResult(
                        validated=True,
                        system=event.system,
                        check_description=(
                            f"Post-action health check for {event.system.value} "
                            f"(confirmed on poll {attempt}/{config.max_attempts})"
                        ),
                        actual_state=raw,
                    ),
                    poll_history,
                )

            # Not healthy yet — wait before next attempt
            if attempt < config.max_attempts:
                interval = min(
                    config.base_interval_s * attempt,
                    config.max_interval_s,
                )
                await asyncio.sleep(interval)

        # Exhausted attempts
        final = poll_history[-1] if poll_history else {}
        return (
            ValidationResult(
                validated=False,
                system=event.system,
                check_description=(
                    f"Post-action health check for {event.system.value} "
                    f"— not healthy after {config.max_attempts} poll(s)"
                ),
                actual_state=final,
            ),
            poll_history,
        )
