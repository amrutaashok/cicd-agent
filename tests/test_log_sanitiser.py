"""Tests for log sanitisation — secrets must never reach the AI model."""

from cicd_agent.utils.log_sanitiser import redact_secrets, sanitise_log, trim_log


def test_redacts_github_token():
    log = "Authenticating with token ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef1234"
    result = redact_secrets(log)
    assert "ghp_" not in result
    assert "<GH_TOKEN>" in result


def test_redacts_key_value_pair():
    log = "export API_KEY=supersecretvalue123"
    result = redact_secrets(log)
    assert "supersecretvalue123" not in result
    assert "<REDACTED>" in result


def test_redacts_bearer_token():
    log = "Authorization: Bearer eyJhbGciOiJSUzI1NiJ9.payload.signature"
    result = redact_secrets(log)
    assert "eyJhbGciOiJSUzI1NiJ9" not in result


def test_redacts_basic_auth_in_url():
    log = "Cloning from https://user:mysecretpassword@github.com/org/repo.git"
    result = redact_secrets(log)
    assert "mysecretpassword" not in result
    assert "<REDACTED>" in result


def test_trim_keeps_tail():
    # The tail is more useful — it contains the actual error
    log = "A" * 100 + "ERROR: test failed"
    result = trim_log(log, max_bytes=50)
    assert "ERROR: test failed" in result
    assert "[...trimmed...]" in result


def test_trim_keeps_short_log_intact():
    log = "Build succeeded in 42s"
    result = trim_log(log, max_bytes=1000)
    assert result == log


def test_sanitise_combines_both():
    log = "TOKEN=abc123\n" + "X" * 10000 + "\nERROR: NullPointerException"
    result = sanitise_log(log, max_bytes=200)
    assert "abc123" not in result
    assert "NullPointerException" in result
