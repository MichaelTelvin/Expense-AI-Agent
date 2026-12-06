"""Prepare local study configuration without printing or replacing API secrets."""

import hashlib
import json
import secrets
from pathlib import Path

from dotenv import dotenv_values, set_key
from sqlalchemy.engine import URL, make_url

ROOT = Path(__file__).resolve().parents[1]


def main():
    env_file = ROOT / ".env"
    values = dotenv_values(env_file)
    port = int(values.get("EXPENSE_POSTGRES_PORT") or "5433")
    if not 1024 <= port <= 65535:
        raise ValueError("EXPENSE_POSTGRES_PORT must be between 1024 and 65535")
    previous = values.get("EXPENSE_DATABASE_URL")
    if previous and not any(
        marker in previous
        for marker in (
            "URL_ENCODED_PASSWORD",
            "PROJECT:REGION:INSTANCE",
            "SET_LOCAL_PASSWORD",
        )
    ):
        url = make_url(previous)
        if (url.drivername, url.host, url.port, url.database) != (
            "postgresql+asyncpg",
            "127.0.0.1",
            port,
            "expenses",
        ):
            raise ValueError(
                "Existing database configuration is not the local study database; refusing to overwrite it"
            )
        if (
            not values.get("EXPENSE_POSTGRES_PASSWORD")
            or url.password != values["EXPENSE_POSTGRES_PASSWORD"]
        ):
            raise ValueError(
                "Existing database password does not match Compose configuration; refusing to replace it"
            )

    password = values.get("EXPENSE_POSTGRES_PASSWORD")
    if not password or password == "REPLACE_WITH_RANDOM_VALUE":
        password = secrets.token_urlsafe(32)
    updates = {
        "GOOGLE_GENAI_USE_ENTERPRISE": "false",
        "GOOGLE_GENAI_USE_VERTEXAI": "false",
        "EXPENSE_POSTGRES_PORT": str(port),
        "EXPENSE_POSTGRES_PASSWORD": password,
        "EXPENSE_DATABASE_URL": URL.create(
            "postgresql+asyncpg",
            username="expense_app",
            password=password,
            host="127.0.0.1",
            port=port,
            database="expenses",
        ).render_as_string(hide_password=False),
    }
    if values.get("EXPENSE_MODEL_BACKEND", "gemini") == "litellm":
        updates.pop("GOOGLE_GENAI_USE_ENTERPRISE")
        updates.pop("GOOGLE_GENAI_USE_VERTEXAI")
    if values.get("SESSION_SERVICE_URI") and values["SESSION_SERVICE_URI"] != previous:
        raise ValueError(
            "Custom SESSION_SERVICE_URI is configured; review it before switching to local storage"
        )
    if values.get("SESSION_SERVICE_URI"):
        updates["SESSION_SERVICE_URI"] = updates["EXPENSE_DATABASE_URL"]

    if values.get("EXPENSE_MANAGER_CREDENTIALS", "[]") in {"", "[]"}:
        token = secrets.token_urlsafe(32)
        updates["EXPENSE_LOCAL_MANAGER_TOKEN"] = token
        updates["EXPENSE_MANAGER_CREDENTIALS"] = json.dumps(
            [
                {
                    "identity": "local-study-manager",
                    "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                    "subscriptions": ["expenses", "test-sub"],
                }
            ]
        )
    # Create/restrict the file before writing credentials, not after.
    env_file.touch(mode=0o600, exist_ok=True)
    env_file.chmod(0o600)
    for key, value in updates.items():
        set_key(env_file, key, value)
    env_file.chmod(0o600)
    print(f"Local PostgreSQL on 127.0.0.1:{port} configured.")
    print(
        "Existing model settings, API keys and manager configuration preserved; generated credentials are in the ignored .env."
    )
    if values.get("EXPENSE_MODEL_BACKEND", "gemini") != "litellm" and not (
        values.get("GEMINI_API_KEY") or values.get("GOOGLE_API_KEY")
    ):
        print("Set GEMINI_API_KEY in .env before using model-backed expense review.")


if __name__ == "__main__":
    main()
