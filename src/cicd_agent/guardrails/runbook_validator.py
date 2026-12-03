"""
Runbook validator — catches configuration errors at load time, not at runtime.

Validates:
- Required fields are present on every action.
- risk_level and approval_mode use known values.
- max_attempts is a positive integer.
- Every precondition has a 'type' and 'description'.
- Known precondition types have required sub-fields.
- No duplicate action IDs.
- medium/high risk actions use approval_mode=human.

Usage:
    from cicd_agent.guardrails.runbook_validator import validate_runbook
    errors = validate_runbook(raw_yaml_dict)
    if errors:
        raise ValueError("Invalid runbook:\\n" + "\\n".join(errors))
"""

from __future__ import annotations

from typing import Any

KNOWN_RISK_LEVELS = {"low", "medium", "high"}
KNOWN_APPROVAL_MODES = {"auto", "human"}
KNOWN_FOLLOW_UPS = {"revert_issue"}
KNOWN_KINDS = {"remediate", "escalate"}
KNOWN_PRECONDITION_TYPES = {
    "run_attempt_limit",
    "files_changed",
    "service_health",
    "deployment_history",
    "pipeline_state",
    "no_active_incident",
    "time_window",
}
REQUIRED_SERVICE_HEALTH_FIELDS = {"target"}
REQUIRED_RUN_ATTEMPT_FIELDS = {"max"}
REQUIRED_FILES_CHANGED_FIELDS = {"allowed_patterns"}
REQUIRED_PIPELINE_STATE_FIELDS = {"target", "allowed_states"}
REQUIRED_DEPLOYMENT_HISTORY_FIELDS: set[str] = set()  # min_revisions has a default


def validate_runbook(data: dict[str, Any]) -> list[str]:
    """Return a list of error strings. Empty list means valid."""
    errors: list[str] = []

    if "version" not in data:
        errors.append("Missing top-level 'version' field.")

    actions = data.get("actions", [])
    if not isinstance(actions, list):
        errors.append("'actions' must be a list.")
        return errors

    seen_ids: set[str] = set()

    for i, action in enumerate(actions):
        prefix = f"actions[{i}] (id={action.get('id', '?')})"

        # Required fields
        for field in ("id", "description", "applies_to", "risk_level", "approval_mode", "max_attempts"):
            if field not in action:
                errors.append(f"{prefix}: missing required field '{field}'.")

        action_id = action.get("id")
        if action_id:
            if action_id in seen_ids:
                errors.append(f"Duplicate action ID: '{action_id}'.")
            seen_ids.add(action_id)

        # Risk level
        risk = action.get("risk_level")
        if risk and risk not in KNOWN_RISK_LEVELS:
            errors.append(f"{prefix}: unknown risk_level '{risk}'. Must be one of {KNOWN_RISK_LEVELS}.")

        # Approval mode
        approval = action.get("approval_mode")
        if approval and approval not in KNOWN_APPROVAL_MODES:
            errors.append(f"{prefix}: unknown approval_mode '{approval}'. Must be one of {KNOWN_APPROVAL_MODES}.")

        # medium/high risk should require human approval
        if risk in ("medium", "high") and approval == "auto":
            errors.append(
                f"{prefix}: risk_level '{risk}' should use approval_mode='human', not 'auto'. "
                "Medium and high risk actions require human approval."
            )

        # max_attempts
        max_attempts = action.get("max_attempts")
        if max_attempts is not None:
            if not isinstance(max_attempts, int) or max_attempts < 1:
                errors.append(f"{prefix}: max_attempts must be a positive integer, got '{max_attempts}'.")

        # kind
        kind = action.get("kind", "remediate")
        if kind not in KNOWN_KINDS:
            errors.append(
                f"{prefix}: unknown kind '{kind}'. Must be one of {sorted(KNOWN_KINDS)}."
            )

        # follow_up
        follow_up = action.get("follow_up", [])
        if not isinstance(follow_up, list):
            errors.append(f"{prefix}: 'follow_up' must be a list.")
        else:
            for step in follow_up:
                if step not in KNOWN_FOLLOW_UPS:
                    errors.append(
                        f"{prefix}: unknown follow_up '{step}'. "
                        f"Known values: {sorted(KNOWN_FOLLOW_UPS)}."
                    )

        # applies_to
        applies_to = action.get("applies_to", [])
        if not isinstance(applies_to, list) or len(applies_to) == 0:
            errors.append(f"{prefix}: 'applies_to' must be a non-empty list.")

        # Preconditions
        preconditions = action.get("preconditions", [])
        for j, pc in enumerate(preconditions):
            pc_prefix = f"{prefix} preconditions[{j}]"

            if "type" not in pc:
                errors.append(f"{pc_prefix}: missing 'type' field.")
                continue
            if "description" not in pc:
                errors.append(f"{pc_prefix}: missing 'description' field.")

            ptype = pc.get("type")
            if ptype and ptype not in KNOWN_PRECONDITION_TYPES:
                errors.append(
                    f"{pc_prefix}: unknown precondition type '{ptype}'. "
                    f"Known types: {sorted(KNOWN_PRECONDITION_TYPES)}."
                )

            # Type-specific required fields
            if ptype == "run_attempt_limit":
                for f in REQUIRED_RUN_ATTEMPT_FIELDS:
                    if f not in pc:
                        errors.append(f"{pc_prefix}: run_attempt_limit requires field '{f}'.")
            elif ptype == "files_changed":
                for f in REQUIRED_FILES_CHANGED_FIELDS:
                    if f not in pc:
                        errors.append(f"{pc_prefix}: files_changed requires field '{f}'.")
                patterns = pc.get("allowed_patterns", [])
                if not isinstance(patterns, list) or len(patterns) == 0:
                    errors.append(f"{pc_prefix}: 'allowed_patterns' must be a non-empty list.")
            elif ptype == "service_health":
                for f in REQUIRED_SERVICE_HEALTH_FIELDS:
                    if f not in pc:
                        errors.append(f"{pc_prefix}: service_health requires field '{f}'.")
            elif ptype == "pipeline_state":
                for f in REQUIRED_PIPELINE_STATE_FIELDS:
                    if f not in pc:
                        errors.append(f"{pc_prefix}: pipeline_state requires field '{f}'.")
                states = pc.get("allowed_states", [])
                if not isinstance(states, list) or len(states) == 0:
                    errors.append(f"{pc_prefix}: 'allowed_states' must be a non-empty list.")

    return errors
