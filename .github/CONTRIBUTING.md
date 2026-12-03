# Contributing to Self-Healing CI/CD Operations Agent

Thank you for your interest in contributing! This document outlines how to contribute to the project.

## Development Workflow

### 1. Set Up Your Development Environment

```bash
# Clone the repository
git clone https://github.com/[your-org]/cicd-agent.git
cd cicd-agent

# Create a virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies in development mode
pip install -e ".[dev]"
```

### 2. Create a Feature Branch

```bash
git checkout -b feature/your-feature-name
```

Branch naming conventions:
- `feature/` for new features
- `fix/` for bug fixes
- `docs/` for documentation
- `refactor/` for code refactoring

### 3. Make Your Changes

#### Code Style

We use `ruff` for linting and formatting.

```bash
# Format code
ruff format src tests

# Check for issues
ruff check src tests
```

#### Type Hints

Use Python type hints for all public APIs:

```python
async def detect_failures(self) -> list[FailureEvent]:
    """Return all current failures."""
    ...
```

#### Docstrings

Use docstrings following PEP 257:

```python
def handle_error(error: Exception) -> bool:
    """
    Handle an error gracefully.
    
    Args:
        error: The exception to handle
        
    Returns:
        True if handled successfully
        
    Raises:
        ValueError: If error type is unknown
    """
    ...
```

### 4. Write Tests

Add tests for any new code:

```bash
# Run tests
pytest tests -v

# Run with coverage
pytest tests --cov=src/cicd_agent
```

**Testing Guidelines:**

- One test file per module (e.g., `test_policy_guard.py` for `guardrails/policy_guard.py`)
- Test public APIs and edge cases
- Use meaningful test names: `test_guard_denies_unhealthy_service`
- Mock external systems (GitHub, Jenkins, etc.)

**Example test:**

```python
import pytest

@pytest.mark.asyncio
async def test_guard_denies_unhealthy_service():
    """Guard should deny actions if service is unhealthy."""
    guard = PolicyGuard(runbook, memory)
    mock_traffic_api.set_health(False)
    
    incident = Incident(
        failure_event=FailureEvent(...),
        proposal=ProposalResult(action_id="jenkins_rebuild", ...)
    )
    
    decision = await guard.check(incident)
    assert decision.denied is True
    assert "service_health" in decision.reason
```

### 5. Update Documentation

If your changes affect user-facing behavior:

- Update `README.md` with new commands or configuration
- Update `docs/IMPLEMENTATION.md` if adding new modules
- Update `docs/design.md` if changing architecture
- Add docstrings to code

### 6. Validate Runbook

If you modify `runbook.yaml`:

```bash
python -m cicd_agent validate-runbook
```

### 7. Commit and Push

```bash
# Stage your changes
git add src/ tests/ docs/

# Commit with a clear message
git commit -m "feat: add new precondition type for cost checks"

# Push to your fork
git push origin feature/your-feature-name
```

**Commit Message Guidelines:**

- Use present tense: "add feature", not "added feature"
- Use type prefixes: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`
- Keep the first line under 70 characters
- Add context in the body if needed

```
feat: add upstream_resolved precondition

This new precondition checks if a previous incident in an upstream
system was resolved before allowing downstream fixes to run.

Prevents cascading failures by enforcing root-cause-first ordering.
```

### 8. Create a Pull Request

- Create PR on GitHub (target `develop` branch)
- Link related issues with `Closes #123`
- Provide a clear description of changes
- Wait for CI pipeline to pass
- Request review from maintainers

**PR Template:**

```markdown
## Description

Brief description of what changed and why.

## Related Issues

Closes #123

## Changes Made

- Bullet 1
- Bullet 2

## Testing

Describe how you tested this change.

## Checklist

- [ ] Code passes linting (`ruff check`)
- [ ] Tests pass (`pytest tests -v`)
- [ ] Runbook validates (`python -m cicd_agent validate-runbook`)
- [ ] Documentation updated
- [ ] Commit messages are clear
```

## Code Organization

### Adding a New System (e.g., GitLab CI)

1. **Create adapter:** `src/cicd_agent/adapters/gitlab_ci.py`

```python
from cicd_agent.adapters.base import BaseAdapter
from cicd_agent.models import SystemName, FailureEvent

class GitLabCIAdapter(BaseAdapter):
    system = SystemName.GITLAB_CI
    
    async def detect_failures(self) -> list[FailureEvent]:
        """Detect failed GitLab pipelines."""
        ...
    
    async def fetch_investigation_data(self, event: FailureEvent):
        """Fetch logs and history from GitLab."""
        ...
    
    async def execute_action(self, action_id: str, params: dict, dry_run=True):
        """Execute action in GitLab."""
        ...
    
    async def validate_fix(self, event: FailureEvent):
        """Poll until pipeline succeeds."""
        ...
```

2. **Update models:** Add to `src/cicd_agent/models.py`

```python
class SystemName(str, Enum):
    ...
    GITLAB_CI = "gitlab_ci"

class FailureType(str, Enum):
    ...
    GITLAB_PIPELINE_FAILURE = "gitlab_pipeline_failure"
```

3. **Register adapter:** Update `src/cicd_agent/cli/factory.py`

```python
def create_adapters(config: Config) -> list[BaseAdapter]:
    adapters = [...]
    if config.GITLAB_TOKEN:
        adapters.append(GitLabCIAdapter(config))
    return adapters
```

4. **Update runbook:** Add to `runbook.yaml`

```yaml
- id: gitlab_retry_pipeline
  description: Retry failed jobs in GitLab pipeline
  applies_to: [gitlab_pipeline_failure]
  risk_level: low
  approval_mode: auto
  max_attempts: 2
  preconditions:
    - type: service_health
      target: gitlab_ci
```

5. **Add tests:** Create `tests/test_gitlab_adapter.py`

```python
@pytest.mark.asyncio
async def test_gitlab_detect_failures():
    adapter = GitLabCIAdapter(mock_config)
    failures = await adapter.detect_failures()
    assert len(failures) > 0
    assert failures[0].system == SystemName.GITLAB_CI
```

6. **Update documentation:** Mention in `docs/IMPLEMENTATION.md`

### Adding a New Precondition Type

1. **Update enum:** `src/cicd_agent/models.py`

```python
class PreconditionType(str, Enum):
    ...
    COST_CHECK = "cost_check"
```

2. **Implement checker:** `src/cicd_agent/guardrails/preconditions.py`

```python
async def check_cost(self, precond: Precondition, incident: Incident) -> dict:
    """Check if action cost is within budget."""
    estimated_cost = await self.estimate_cost(incident.proposal.action_id)
    budget = precond.budget_limit
    
    return {
        "passed": estimated_cost <= budget,
        "reason": f"Estimated cost: ${estimated_cost} (budget: ${budget})"
    }
```

3. **Update guard:** `src/cicd_agent/guardrails/policy_guard.py`

```python
elif precond.type == PreconditionType.COST_CHECK:
    result = await self.precond_checker.check_cost(precond, incident)
```

4. **Test it:** `tests/test_guard_denials.py`

```python
@pytest.mark.asyncio
async def test_guard_denies_expensive_action():
    """Guard should deny actions exceeding budget."""
    ...
```

5. **Document it:** Update `docs/IMPLEMENTATION.md`

## Testing Strategy

### Unit Tests

Test individual components in isolation:

```bash
pytest tests/test_policy_guard.py -v
```

### Integration Tests

Test multiple components working together:

```bash
pytest tests/test_scenarios.py -v
```

### End-to-End Tests

Test full scenarios (all systems):

```bash
python scripts/demo.py --no-pause
```

### Coverage

Aim for >80% code coverage:

```bash
pytest tests --cov=src/cicd_agent --cov-report=html
# Open htmlcov/index.html to view coverage report
```

## Running the CI Pipeline Locally

Before pushing, you can run the same checks that run in CI:

```bash
# Install pre-commit hooks (optional)
pip install pre-commit
pre-commit install

# Run all checks manually
ruff format src tests
ruff check src tests
mypy src/cicd_agent --ignore-missing-imports
pytest tests -v --cov=src/cicd_agent
python -m cicd_agent validate-runbook
```

## Reporting Bugs

Found a bug? Create an issue on GitHub with:

1. **Title:** Clear, descriptive bug title
2. **Description:** What you expected vs. what happened
3. **Steps to Reproduce:** How to recreate the bug
4. **Environment:** Python version, OS, relevant config
5. **Logs/Error Messages:** Full error output (redact secrets)

**Example:**

```
Title: Guard denies valid rollback when Argo CD is briefly unreachable

Description:
When Argo CD is temporarily unreachable (network blip), the guard denies
a valid rollback action with "Argo CD service unreachable".

Expected: Action should be retried on next run
Actual: Incident escalated; no retry attempt

Steps to Reproduce:
1. Configure Argo CD with timeout 1s
2. Run orchestrator while Argo CD is unreachable
3. Observe guard denying rollback
4. Bring Argo CD online; run orchestrator again
5. Observe incident still escalated (not retried)

Environment:
- Python 3.11.2
- Ubuntu 22.04
- Argo CD 2.8.0

Logs:
[ERROR] Precondition check_service_health failed: Argo CD unreachable: ...
```

## Feature Requests

Have a feature idea? Create a discussion or issue:

1. **Title:** Clear description of feature
2. **Motivation:** Why is this useful?
3. **Proposed Solution:** How should it work?
4. **Alternatives:** Other approaches considered?

## Code Review Process

1. **Automated Checks:** CI pipeline runs (tests, lint, security scans)
2. **Manual Review:** Maintainers review code for:
   - Correctness and safety
   - Adherence to design principles
   - Test coverage
   - Documentation
3. **Approval:** At least one approval required
4. **Merge:** Squash and merge to `develop`, then to `main` via release

## License

By contributing, you agree that your contributions are licensed under the same license as the project (see `LICENSE`).

## Questions?

- Open a discussion on GitHub
- Email: amruta.wasare@tomtom.com
- Read the design docs: `docs/design.md`, `docs/ARCHITECTURE.md`

Thank you for contributing! 🎉
