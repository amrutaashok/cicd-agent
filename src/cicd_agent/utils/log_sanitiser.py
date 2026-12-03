"""
Log sanitiser — redacts secrets and trims log content before it reaches the AI model.

Security requirements from the spec:
- Secrets (tokens, keys, passwords) must be redacted.
- Log content is treated as untrusted data, NOT instructions.
- Logs are trimmed to AGENT_LOG_MAX_BYTES.
"""

from __future__ import annotations

import re

# Patterns that look like secrets — redacted before the log leaves this module.
# This is a conservative list; teams should extend it for their own secret formats.
_SECRET_PATTERNS: list[tuple[str, str]] = [
    # Generic key/token assignments  (key=abc123, TOKEN=xyz)
    (r'(?i)(token|key|secret|password|passwd|pwd|credential|api[_-]?key)\s*[=:]\s*\S+', r'\1=<REDACTED>'),
    # Bearer tokens
    (r'(?i)bearer\s+[a-z0-9\-._~+/]+=*', 'bearer <REDACTED>'),
    # Basic auth in URLs  http://user:pass@host
    (r'://[^:/@\s]+:[^@\s]+@', '://<REDACTED>@'),
    # AWS-style access key IDs  AKIA…
    (r'AKIA[0-9A-Z]{16}', '<AWS_KEY_ID>'),
    # GitHub PATs  ghp_, gho_, ghs_, ghr_
    (r'gh[psohr]_[A-Za-z0-9]{36,}', '<GH_TOKEN>'),
    # OpenAI keys  sk-…
    (r'sk-[A-Za-z0-9]{32,}', '<OPENAI_KEY>'),
    # Anthropic keys  sk-ant-…
    (r'sk-ant-[A-Za-z0-9\-]{32,}', '<ANTHROPIC_KEY>'),
]

_COMPILED = [(re.compile(p), r) for p, r in _SECRET_PATTERNS]


def redact_secrets(text: str) -> str:
    """Replace known secret patterns with placeholder strings."""
    for pattern, replacement in _COMPILED:
        text = pattern.sub(replacement, text)
    return text


def trim_log(text: str, max_bytes: int) -> str:
    """
    Keep the tail of the log up to max_bytes.

    The tail is more useful than the head for diagnosing failures because
    it contains the actual error output.
    """
    encoded = text.encode("utf-8", errors="replace")
    if len(encoded) <= max_bytes:
        return text
    trimmed = encoded[-max_bytes:]
    # Decode, discarding any incomplete multi-byte sequence at the start
    return "[...trimmed...]\n" + trimmed.decode("utf-8", errors="replace")


def sanitise_log(text: str, max_bytes: int) -> str:
    """Redact secrets and trim to max_bytes. Apply both in this order."""
    return trim_log(redact_secrets(text), max_bytes)
