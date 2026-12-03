---
name: Bug Report
about: Create a report to help us improve
title: "[BUG] "
labels: bug
assignees: ''

---

## Describe the Bug

A clear and concise description of what the bug is.

## Expected Behavior

What you expected to happen.

## Actual Behavior

What actually happened instead.

## Steps to Reproduce

Steps to reproduce the behavior:

1. ...
2. ...
3. ...

## Environment

- **Python Version:** (e.g., 3.11.2)
- **OS:** (e.g., Ubuntu 22.04, Windows 11)
- **cicd-agent Version:** (e.g., 0.1.0)
- **Model Provider:** (anthropic, openai, azure, stub)

## Configuration

Relevant configuration (redact secrets):

```yaml
AGENT_EXECUTE: false
APPROVAL_CHANNEL: cli
# ... other config
```

## Error Logs

Include full error message and stack trace (redact secrets):

```
Traceback (most recent call last):
  File "...", line X, in ...
    ...
Error: ...
```

## Additional Context

Add any other context about the problem here (screenshots, related issues, design docs, etc.)

