## Description

Provide a brief description of the changes in this PR. What problem does it solve? What feature does it add?

## Related Issues

Closes #(issue number)

If this PR relates to other issues or PRs, mention them here.

## Type of Change

- [ ] Bug fix (fixes an issue without changing existing functionality)
- [ ] New feature (adds functionality without breaking changes)
- [ ] Breaking change (changes that would cause existing functionality to change)
- [ ] Documentation update
- [ ] Runbook update
- [ ] Code refactoring

## Changes Made

Describe the specific changes made in this PR:

- Change 1
- Change 2
- Change 3

## Testing

Describe how you tested these changes. Include:

- [ ] Unit tests added/updated
- [ ] Integration tests added/updated
- [ ] Manual testing performed

**Test Results:**

```
pytest tests -v --cov=src/cicd_agent
```

Include relevant test output here.

## Checklist

Before submitting, ensure:

- [ ] Code follows the style guidelines (run `ruff format` and `ruff check`)
- [ ] Type hints are added for all public APIs
- [ ] Docstrings are updated/added
- [ ] Tests pass locally (`pytest tests -v`)
- [ ] Runbook validates (`python -m cicd_agent validate-runbook`)
- [ ] No new warnings or errors in CI
- [ ] Documentation updated (if needed)
- [ ] Commit messages are clear and descriptive
- [ ] No sensitive data (secrets, keys, credentials) in the code

## Breaking Changes

If this PR introduces breaking changes, describe them here and explain migration path:

- Change 1: ...
- Migrate by: ...

## Screenshots / Evidence

If applicable, add screenshots, logs, or other evidence:

## Additional Context

Add any other context about the PR here (design decisions, tradeoffs, known limitations, etc.)

---

**Reviewer Checklist:**

- [ ] Code is clear and maintainable
- [ ] Design is sound (follows architecture principles)
- [ ] Tests adequately cover the changes
- [ ] No security concerns
- [ ] Documentation is accurate
- [ ] Performance impact is acceptable
- [ ] Runbook is consistent with implementation

