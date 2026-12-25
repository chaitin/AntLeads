"""Tests for file-based secret loading and production fail-closed behavior."""

import pytest

from apps.api.config import MIN_SECRET_LENGTH, Settings

GOOD_SESSION = "s" * MIN_SECRET_LENGTH
GOOD_MCP = "m" * MIN_SECRET_LENGTH


def _clear_env(monkeypatch):
    for name in [
        "SESSION_SECRET_KEY",
        "SESSION_SECRET_KEY_FILE",
        "MCP_API_KEY",
        "MCP_API_KEY_FILE",
        "SESSION_SECRET_KEY_PREVIOUS",
        "SESSION_SECRET_KEY_PREVIOUS_FILE",
        "APP_ENV",
    ]:
        monkeypatch.delenv(name, raising=False)


def test_production_loads_secrets_from_files(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    session_file = tmp_path / "session"
    mcp_file = tmp_path / "mcp"
    session_file.write_text(GOOD_SESSION + "\n")
    mcp_file.write_text(GOOD_MCP + "\n")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY_FILE", str(session_file))
    monkeypatch.setenv("MCP_API_KEY_FILE", str(mcp_file))
    settings = Settings(_env_file=None)
    assert settings.SESSION_SECRET_KEY == GOOD_SESSION
    assert settings.MCP_API_KEY == GOOD_MCP


def test_production_rejects_direct_environment_secret(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY", GOOD_SESSION)
    with pytest.raises(ValueError, match="SESSION_SECRET_KEY_FILE"):
        Settings(_env_file=None)


def test_production_fails_when_secret_file_missing_or_short(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY_FILE", str(tmp_path / "missing"))
    monkeypatch.setenv("MCP_API_KEY_FILE", str(tmp_path / "missing2"))
    with pytest.raises(ValueError, match="missing or unreadable"):
        Settings(_env_file=None)

    short = tmp_path / "short"
    short.write_text("tiny")
    monkeypatch.setenv("SESSION_SECRET_KEY_FILE", str(short))
    with pytest.raises(ValueError, match="at least"):
        Settings(_env_file=None)


def test_development_allows_disposable_direct_environment(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.setenv("SESSION_SECRET_KEY", "dev-secret")
    monkeypatch.setenv("MCP_API_KEY", "dev-mcp")
    settings = Settings(_env_file=None)
    assert settings.SESSION_SECRET_KEY == "dev-secret"
    assert settings.MCP_API_KEY == "dev-mcp"


def test_production_rejects_direct_secret_from_dotenv(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "APP_ENV=production\n" f"SESSION_SECRET_KEY={GOOD_SESSION}\n" f"MCP_API_KEY={GOOD_MCP}\n"
    )
    with pytest.raises(ValueError, match="SESSION_SECRET_KEY_FILE"):
        Settings(_env_file=env_file)


def test_production_requires_secret_file_paths(monkeypatch):
    _clear_env(monkeypatch)
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ValueError, match="SESSION_SECRET_KEY_FILE is required"):
        Settings(_env_file=None)


def test_production_rejects_direct_previous_key(tmp_path, monkeypatch):
    _clear_env(monkeypatch)
    session_file = tmp_path / "session"
    mcp_file = tmp_path / "mcp"
    session_file.write_text(GOOD_SESSION)
    mcp_file.write_text(GOOD_MCP)
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("SESSION_SECRET_KEY_FILE", str(session_file))
    monkeypatch.setenv("MCP_API_KEY_FILE", str(mcp_file))
    monkeypatch.setenv("SESSION_SECRET_KEY_PREVIOUS", GOOD_SESSION)
    with pytest.raises(ValueError, match="SESSION_SECRET_KEY_PREVIOUS_FILE"):
        Settings(_env_file=None)
