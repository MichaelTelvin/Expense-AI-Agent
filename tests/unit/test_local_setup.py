"""Local setup must not rotate credentials or replace a non-study database."""

import hashlib
import json

import pytest
from dotenv import dotenv_values

from scripts import configure_local


def test_setup_preserves_api_key_and_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.setattr(configure_local, "ROOT", tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "GEMINI_API_KEY='synthetic-api-key'\nGOOGLE_GENAI_USE_ENTERPRISE='true'\n"
    )
    configure_local.main()
    first = dotenv_values(env_file)
    configure_local.main()
    assert dotenv_values(env_file) == first
    assert first["GEMINI_API_KEY"] == "synthetic-api-key"
    assert first["GOOGLE_GENAI_USE_ENTERPRISE"] == "false"
    assert first["GOOGLE_GENAI_USE_VERTEXAI"] == "false"
    credentials = json.loads(first["EXPENSE_MANAGER_CREDENTIALS"])
    assert (
        credentials[0]["token_sha256"]
        == hashlib.sha256(first["EXPENSE_LOCAL_MANAGER_TOKEN"].encode()).hexdigest()
    )
    assert env_file.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize(
    "contents",
    [
        "EXPENSE_DATABASE_URL='postgresql+asyncpg://user:secret@production.example.com/expenses'\n",
        "SESSION_SERVICE_URI='postgresql+asyncpg://user:secret@production.example.com/sessions'\n",
    ],
)
def test_setup_refuses_to_overwrite_other_database_configuration(
    tmp_path, monkeypatch, contents
):
    monkeypatch.setattr(configure_local, "ROOT", tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text(contents)
    with pytest.raises(ValueError):
        configure_local.main()
    assert env_file.read_text() == contents


def test_local_setup_preserves_non_google_provider(tmp_path, monkeypatch):
    monkeypatch.setattr(configure_local, "ROOT", tmp_path)
    env_file = tmp_path / ".env"
    env_file.write_text(
        "EXPENSE_MODEL_BACKEND=litellm\nEXPENSE_MODEL=openai/custom\nOPENAI_API_KEY=synthetic\nGOOGLE_GENAI_USE_VERTEXAI=true\n"
    )
    configure_local.main()
    saved = dotenv_values(env_file)
    assert saved["EXPENSE_MODEL_BACKEND"] == "litellm"
    assert saved["EXPENSE_MODEL"] == "openai/custom"
    assert saved["OPENAI_API_KEY"] == "synthetic"
    assert saved["GOOGLE_GENAI_USE_VERTEXAI"] == "true"
