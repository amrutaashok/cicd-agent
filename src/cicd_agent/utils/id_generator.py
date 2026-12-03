"""Deterministic incident ID generation."""

from __future__ import annotations

import hashlib


def make_incident_id(system: str, external_id: str) -> str:
    """
    Return a short, stable incident ID from (system, external_id).

    Using a hash means the same external event always maps to the same incident ID,
    which makes the memory deduplication reliable across agent runs.
    """
    raw = f"{system}:{external_id}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:12]
    return f"INC-{digest}"
